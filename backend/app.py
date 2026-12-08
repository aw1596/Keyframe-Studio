"""Keyframe Studio 本地后端：视频导入 -> 按画面内容切分 -> 输出关键帧与片段。"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
import numpy as np
from pydantic import BaseModel

import analyzer

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "outputs"
# 拖拽/粘贴导入的视频副本统一放项目 media/imports/，方便整理与拷贝
MEDIA_IMPORTS = PROJECT_ROOT / "media" / "imports"
# 工程数据（meta/缩略图/预览关键帧/波形缓存）同样收口到 media/ 下
VIDEOS_DIR = PROJECT_ROOT / "media" / "workspace"
# 旧版工程数据位置，启动时自动迁移
LEGACY_VIDEOS_DIR = BASE_DIR / "data" / "videos"
CONFIG_PATH = PROJECT_ROOT / "config.json"
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
MEDIA_IMPORTS.mkdir(parents=True, exist_ok=True)

ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".mpg", ".mpeg"}
# 人工编辑分段时允许的最短时长，比自动分析（0.15s）略宽，避免拖动时产生看不见的碎段
MIN_SEGMENT_SECONDS = 0.2
MEDIA_TYPES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".m4v": "video/mp4",
    ".ts": "video/mp2t", ".mts": "video/mp2t", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
}

def heal_stale_analyzing() -> None:
    """启动自愈：进程被 Ctrl+C 或崩溃中断后，meta.json 可能停在 analyzing。

    任务只存在内存里，重启后必然丢失；残留的 analyzing 会让前端一直认为
    素材正在处理，按钮全部置灰，却找不到可操作的任务。启动时统一回滚：
    已有切分结果回到 segmented，否则回到 imported，素材立刻恢复可操作。
    """
    healed = 0
    for meta_file in VIDEOS_DIR.glob("*/meta.json"):
        try:
            # 与 load_meta 保持一致，兼容手动编辑后带 BOM 的文件
            meta = json.loads(meta_file.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if meta.get("status") != "analyzing":
            continue
        meta["status"] = "segmented" if meta.get("segments") else "imported"
        try:
            meta_file.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            healed += 1
        except Exception:
            continue
    if healed:
        print(f"[self-heal] 已恢复 {healed} 个被中断的素材状态", flush=True)


def purge_missing_sources() -> None:
    """启动时清理源文件已丢失的复制导入素材。

    副本位于 media/imports 下的素材（拖拽/粘贴导入），文件没了即素材
    永久不可用，留着只会让前端反复请求 404；路径引用的素材不清理，
    原文件可能只是暂时不可达（如移动硬盘未挂载），插回后自动恢复。
    """
    removed = 0
    for p in VIDEOS_DIR.glob("*/meta.json"):
        try:
            meta = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        sp = meta.get("source_path")
        if not sp:
            continue
        try:
            copy_file = Path(sp).resolve()
            is_copy = copy_file.is_relative_to(MEDIA_IMPORTS.resolve())
        except OSError:
            is_copy = False
        if not is_copy or copy_file.exists():
            continue
        shutil.rmtree(p.parent, ignore_errors=True)
        removed += 1
    if removed:
        print(f"[self-heal] 已清理 {removed} 个源文件丢失的失效素材", flush=True)


def migrate_workspace() -> None:
    """旧版工程数据在 backend/data/videos，启动时整体迁移到 media/workspace。"""
    if not LEGACY_VIDEOS_DIR.exists():
        return
    moved = 0
    for d in LEGACY_VIDEOS_DIR.iterdir():
        dest = VIDEOS_DIR / d.name
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        shutil.move(str(d), str(dest))
        moved += 1
    if moved:
        print(f"[migrate] 已迁移 {moved} 个素材的工程数据到 media/workspace", flush=True)
    # 旧目录清空后连同 backend/data 一起移除，保持 backend 目录干净
    try:
        LEGACY_VIDEOS_DIR.rmdir()
        LEGACY_VIDEOS_DIR.parent.rmdir()
    except OSError:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    migrate_workspace()
    heal_stale_analyzing()
    purge_missing_sources()
    yield


app = FastAPI(title="Keyframe Studio", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    # 只放行本机前端（Vite 开发服务器，端口可能变化），
    # 避免任意网站跨域调用本地接口读写素材
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

JOBS = {}
JOBS_LOCK = threading.Lock()
ANALYZE_LOCK = threading.Lock()

# 任务一旦进入这些状态就不会再变化，任务窗口据此区分「进行中」和「已结束」
JOB_FINAL_STATUS = {"done", "error", "cancelled"}


class JobCancelled(Exception):
    """分析线程收到取消请求后抛出，用于在检查点中止整个流程。"""


# ---------------------------------------------------------------- 配置
#
# config.json 放在项目根目录，目前只保存一个字段：输出根目录。
# 读取时永远做兜底：文件不存在 / JSON 损坏 / 字段无效都回落到默认 outputs，
# 避免用户改坏一个字符就导致整个工具起不来。

CONFIG_LOCK = threading.Lock()


def _default_config() -> dict:
    # 输出统一收口项目 outputs/；custom_dir 仅在用户选自定义目录时使用
    return {"export_mode": "outputs", "custom_dir": ""}


def load_config() -> dict:
    cfg = _default_config()
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("export_mode") in ("outputs", "custom", "subfolder"):
                    # subfolder 是旧版选项，已统一收口到 outputs
                    cfg["export_mode"] = (
                        "outputs" if data["export_mode"] == "subfolder" else data["export_mode"]
                    )
                # custom_dir 为自定义导出目录；旧配置字段 output_root 作为兜底迁移
                if data.get("custom_dir"):
                    cfg["custom_dir"] = str(data["custom_dir"])
                elif data.get("output_root"):
                    cfg["custom_dir"] = str(data["output_root"])
        except Exception:
            pass  # 配置损坏时静默回落到默认值
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def check_output_dir(path_str: str, required_bytes: int = 0, create: bool = True) -> dict:
    """校验输出目录是否可用：能创建、能写入、剩余空间是否够。

    不直接抛异常，而是返回结构化结果，方便接口把具体原因转成中文提示。
    真正的可写性通过写入并删除一个临时文件来确认，因为目录存在
    不代表有写权限（只读盘、网络盘、权限受限的目录都会在这里暴露）。
    create=False 用于导出前的体积预估：只探测目标盘剩余空间，不真的
    创建目录，避免"还没导出就占掉用户想用的包名"。
    """
    if not path_str or not str(path_str).strip():
        return {"ok": False, "message": "输出目录不能为空"}

    p = Path(str(path_str).strip()).expanduser()
    probe_dir = p
    try:
        if not p.is_absolute():
            p = (BASE_DIR.parent / p).resolve()
        if create:
            p.mkdir(parents=True, exist_ok=True)
        else:
            # 目录还不存在时向上找最近的存在父目录，剩余空间同一块盘
            probe_dir = p
            while not probe_dir.exists() and probe_dir != probe_dir.parent:
                probe_dir = probe_dir.parent
            if not probe_dir.exists():
                return {
                    "ok": False, "path": str(p), "free": 0,
                    "message": f"输出位置无效：{p}",
                }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "path": str(p), "message": f"无法创建目录：{e}"}

    if create:
        probe = p / f".write_test_{uuid.uuid4().hex[:8]}"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "path": str(p), "message": f"目录不可写：{e}"}

    try:
        free = int(shutil.disk_usage(str(probe_dir)).free)
    except Exception:
        free = 0

    if required_bytes and free and free < required_bytes:
        need_gb = required_bytes / 1024 ** 3
        free_gb = free / 1024 ** 3
        return {
            "ok": False, "path": str(p), "free": free, "required": required_bytes,
            "message": f"磁盘空间不足：预计需要约 {need_gb:.2f} GB，当前剩余 {free_gb:.2f} GB",
        }

    return {"ok": True, "path": str(p), "free": free,
            "required": required_bytes, "message": "目录可用"}


# ---------------------------------------------------------------- 基础工具

def video_dir(vid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{8,32}", vid or ""):
        raise HTTPException(404, "视频不存在")
    d = VIDEOS_DIR / vid
    if not d.exists():
        raise HTTPException(404, "视频不存在")
    return d


def load_meta(vid: str) -> dict:
    p = video_dir(vid) / "meta.json"
    if not p.exists():
        raise HTTPException(404, "视频不存在")
    # utf-8-sig 兼容用户手动编辑时编辑器写入的 BOM，避免整个素材无法读取
    return json.loads(p.read_text(encoding="utf-8-sig"))


def save_meta(vid: str, meta: dict) -> None:
    (VIDEOS_DIR / vid / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def source_file(meta: dict) -> Path:
    """素材的源文件路径。

    路径导入的素材直接引用原文件（source_path），拖拽/粘贴导入的素材
    复制到项目 data 目录（source），两种方式在这里统一成一个入口。
    """
    raw = meta.get("source_path")
    p = Path(raw) if raw else VIDEOS_DIR / meta["id"] / meta["source"]
    try:
        missing = not p.exists()
    except OSError:
        # 盘符不可达（读卡器拔出、移动硬盘断开）时 exists 会抛 OSError，
        # 与"文件不存在"同等对待：素材暂时不可用，列表里隐藏，盘插回自动恢复
        missing = True
    if missing:
        raise HTTPException(404, f"源视频不存在或不可达：{p}")
    return p


def keyframe_dir(vid: str) -> Path:
    """关键帧统一放在项目内，作为切分预览缓存；导出时再复制到目标目录。"""
    return VIDEOS_DIR / vid / "keyframes"


def thumb_path(vid: str) -> Path:
    return VIDEOS_DIR / vid / "thumb.jpg"


def create_job(vid: str, job_type: str = "analyze", phase: str = "analyze") -> str:
    """登记一个新的任务并返回任务 id，字段统一在这里初始化。"""
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id, "video_id": vid, "type": job_type,
            "status": "pending", "progress": 0.0, "stage": "排队中", "phase": phase,
            "error": None, "result": None,
            "cancel_requested": False,
            "created_at": now, "updated_at": now,
            "started_at": None, "finished_at": None,
        }
    return job_id


def set_job(job_id: str, **kw) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        now = time.time()
        job.update(kw)
        job["updated_at"] = now
        status = kw.get("status")
        # 首次进入 running 记开始时间，首次进入结束态记结束时间，供任务窗口算耗时
        if status == "running" and job.get("started_at") is None:
            job["started_at"] = now
        if status in JOB_FINAL_STATUS and job.get("finished_at") is None:
            job["finished_at"] = now


def check_cancel(job_id: str) -> None:
    """分析线程在关键节点调用；收到取消标记就抛出中断。"""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job and job.get("cancel_requested"):
            raise JobCancelled()


def drop_video_jobs(vid: str) -> None:
    """删除视频时清理其任务：已结束的直接移除，进行中的先打取消标记交给线程收尾。"""
    with JOBS_LOCK:
        for jid in [k for k, j in JOBS.items() if j.get("video_id") == vid]:
            if JOBS[jid]["status"] in JOB_FINAL_STATUS:
                del JOBS[jid]
            else:
                JOBS[jid]["cancel_requested"] = True


def output_folder_name(original_name: str, vid: str) -> str:
    """导出包的默认名：{素材名}_{id前6位}，用户没填包名时使用。"""
    stem = Path(original_name).stem
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    stem = stem[:60] or "video"
    return f"{stem}_{vid[:6]}"


def sanitize_package_name(raw: str, vid: str, original_name: str) -> str:
    """把用户输入的导出包名净化成合法目录名，空值回落到默认名。"""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(raw or "")).strip(" .")
    return (name[:80] or output_folder_name(original_name, vid))


def public_video(meta: dict) -> dict:
    return {
        "id": meta["id"],
        "name": meta["name"],
        "duration": meta["duration"],
        "width": meta.get("width", 0),
        "height": meta.get("height", 0),
        "fps": meta.get("fps", 0),
        "size": meta.get("size", 0),
        "created_at": meta.get("created_at", 0),
        "status": meta.get("status", "imported"),
        "params": meta.get("params"),
        "segments": meta.get("segments", []),
        "source_path": meta.get("source_path", ""),
        "export_dir": meta.get("export_dir", ""),
        "export_params": meta.get("export_params"),
        "exported_at": meta.get("exported_at", 0),
        "has_thumb": thumb_path(meta["id"]).exists(),
        "segment_count": len(meta.get("segments", [])),
    }


def normalize_segments(items, duration: float, previous: Optional[list] = None) -> list:
    """校验并归一化人工编辑后的分段。

    规则：至少一段、首段从 0 开始、末段结束于视频结尾、相邻段首尾相接、
    每段不短于 MIN_SEGMENT_SECONDS。返回带 id / index / duration 的段列表，
    可直接写回 meta.json。任何不合法都返回具体到段落的 400 提示。

    previous 是应用编辑前的旧分段：人工 K 过且仍落在新段范围内的时间点会
    保留，画面变化曲线也继续挂在首段，避免一次边界微调把手动设置全部冲掉。
    """
    if not items:
        raise HTTPException(400, "至少需要保留一个分段")
    if duration <= 0:
        raise HTTPException(400, "视频时长无效，无法应用分段")

    cleaned = []
    for i, item in enumerate(items):
        try:
            start = float(item.start)
            end = float(item.end)
        except (TypeError, ValueError):
            raise HTTPException(400, f"第 {i + 1} 段的时间格式无效")
        if start != start or end != end:  # NaN
            raise HTTPException(400, f"第 {i + 1} 段的时间格式无效")
        if end <= start:
            raise HTTPException(400, f"第 {i + 1} 段的结束时间必须晚于开始时间")
        if start < -0.001 or end > duration + 0.001:
            raise HTTPException(400, f"第 {i + 1} 段超出视频时长范围")
        cleaned.append([start, end])

    if cleaned[0][0] > 0.05:
        raise HTTPException(400, "首段必须从视频开头开始")
    cleaned[0][0] = 0.0

    for i in range(1, len(cleaned)):
        if abs(cleaned[i][0] - cleaned[i - 1][1]) > 0.05:
            raise HTTPException(400, "相邻分段的边界必须衔接")
        cleaned[i][0] = cleaned[i - 1][1]

    if abs(cleaned[-1][1] - duration) > 0.05:
        raise HTTPException(400, "末段必须结束于视频结尾")
    cleaned[-1][1] = round(duration, 3)

    for i, (start, end) in enumerate(cleaned):
        if end - start < MIN_SEGMENT_SECONDS - 1e-6:
            raise HTTPException(
                400, f"第 {i + 1} 段过短，每段至少 {MIN_SEGMENT_SECONDS} 秒"
            )

    # 旧数据里人工 K 过的时间点，新分段应用后只要仍落在某段内就保留
    manual_times = []
    for old in previous or []:
        if old.get("kf_source") != "manual":
            continue
        try:
            manual_times.append(float(old.get("kf_time")))
        except (TypeError, ValueError):
            continue

    # 变化曲线按全片时间采样，与分段边界无关：重新切分后继续挂在首段
    curve = {}
    if previous and previous[0].get("change_curve"):
        curve = {
            "change_curve": previous[0]["change_curve"],
            "curve_fps": previous[0].get("curve_fps") or 0,
        }

    normalized = []
    for i, (start, end) in enumerate(cleaned):
        # 首段没有前一个切换点，默认打在段中点；其余段打在切点（段起点）
        kf_time = round(start + (end - start) * 0.5 if i == 0 else start, 3)
        kf_source = "auto_mid" if i == 0 else "auto_cut"
        for t in manual_times:
            if start - 0.001 <= t <= end + 0.001:
                kf_time = round(t, 3)
                kf_source = "manual"
                break
        seg = {
            "id": f"seg_{i + 1:03d}",
            "index": i + 1,
            "start": round(start, 3),
            "end": round(end, 3),
            "duration": round(end - start, 3),
            "kf_time": kf_time,
            "kf_source": kf_source,
        }
        if i == 0 and curve:
            seg.update(curve)
        normalized.append(seg)
    return normalized


# ---------------------------------------------------------------- 流式响应

def video_range_response(path: Path, request: Request) -> Response:
    ext = path.suffix.lower()
    media_type = MEDIA_TYPES.get(ext, "application/octet-stream")
    file_size = path.stat().st_size
    range_header = request.headers.get("range")
    is_head = request.method.upper() == "HEAD"
    if not range_header:
        if is_head:
            # HEAD 只返回头部，供浏览器/代理探测文件是否可取
            return Response(
                status_code=200, media_type=media_type,
                headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
            )
        return FileResponse(path, media_type=media_type, headers={"Accept-Ranges": "bytes"})
    m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not m:
        return FileResponse(path, media_type=media_type, headers={"Accept-Ranges": "bytes"})
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "":
        length = int(end_s or 0)
        start = max(0, file_size - length)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    end = min(end, file_size - 1)
    if start > end:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
    length = end - start + 1

    def stream():
        with open(path, "rb") as f:
            f.seek(start)
            remain = length
            while remain > 0:
                chunk = f.read(min(1024 * 1024, remain))
                if not chunk:
                    break
                remain -= len(chunk)
                yield chunk

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    if is_head:
        return Response(status_code=206, media_type=media_type, headers=headers)
    return StreamingResponse(stream(), status_code=206, media_type=media_type, headers=headers)


# ---------------------------------------------------------------- 分析 + 产出

def analysis_job(job_id: str, vid: str, params: dict) -> None:
    """切分任务：只做画面切分 + 关键帧预览，片段在导出时按参数生成。"""
    try:
        d = VIDEOS_DIR / vid
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        src = source_file(meta)

        set_job(job_id, status="pending", stage="等待中", progress=0.0, phase="analyze")
        check_cancel(job_id)  # 排队期间就被取消的，不必再抢分析锁
        with ANALYZE_LOCK:
            check_cancel(job_id)
            set_job(job_id, status="running", stage="读取视频信息",
                    progress=0.02, phase="analyze")

            def on_progress(p: float, stage: str):
                check_cancel(job_id)
                set_job(job_id, progress=round(0.02 + 0.58 * p, 4),
                        stage=stage, phase="analyze")

            result = analyzer.analyze(src, params, on_progress)
            segments = result["segments"]

            # 关键帧放在项目内作为预览缓存，导出时再复制到目标目录
            kf_dir = keyframe_dir(vid)
            if kf_dir.exists():
                shutil.rmtree(kf_dir, ignore_errors=True)
            kf_dir.mkdir(parents=True, exist_ok=True)

            total = len(segments)
            set_job(job_id, progress=0.62, stage="提取关键帧", phase="keyframes")
            kf_done = 0
            kf_lock = threading.Lock()

            def make_keyframe(seg: dict):
                nonlocal kf_done
                # 关键帧打在 seg["kf_time"]：自动切分时=该段起点的切换帧，
                # 人工改过则=用户手动指定的时间点
                t = float(seg.get("kf_time") or (seg["start"] + seg["duration"] * 0.5))
                name = f"{seg['index']:03d}.jpg"
                ok = analyzer.extract_thumb(src, t, kf_dir / name, width=640)
                seg["keyframe"] = name if ok else ""
                seg["clip"] = ""
                with kf_lock:
                    kf_done += 1
                    set_job(job_id, progress=round(0.62 + 0.36 * kf_done / max(1, total), 4),
                            stage=f"提取关键帧 {kf_done}/{total}")

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(make_keyframe, segments))

            meta.update({
                "segments": segments,
                "params": result["params"],
                "status": "segmented",
                "analyzed_at": time.time(),
                "duration": round(result["info"]["duration"], 3),
                "width": result["info"]["width"],
                "height": result["info"]["height"],
                "fps": result["info"]["fps"],
                "export_dir": "",  # 重新切分后旧的导出结果不再对应
            })
            save_meta(vid, meta)
            set_job(job_id, status="done", progress=1.0, stage="完成", phase="done",
                    result={"segment_count": len(segments)})
    except JobCancelled:
        # 用户主动取消：视频回到可再次分析的初始状态，任务记录保留在任务窗口里
        try:
            meta = json.loads((VIDEOS_DIR / vid / "meta.json").read_text(encoding="utf-8"))
            meta["status"] = "imported"
            save_meta(vid, meta)
        except Exception:
            pass
        set_job(job_id, status="cancelled", stage="已取消", error=None)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        try:
            meta = json.loads((VIDEOS_DIR / vid / "meta.json").read_text(encoding="utf-8"))
            meta["status"] = "error"
            save_meta(vid, meta)
        except Exception:
            pass
        set_job(job_id, status="error", stage="处理失败", error=str(e))


def parse_merge_ranges(text: str, segments: list) -> list:
    """把「1-3,5,7-9」解析成按顺序排列的 (start, end, index) 列表。

    支持逗号 / 空格 / 顿号分隔，范围用 - ~ 至 均可；超出范围的段号直接忽略。
    """
    by_index = {s["index"]: s for s in segments}
    ordered = []
    for token in re.split(r"[,，、\s]+", (text or "").strip()):
        if not token:
            continue
        m = re.fullmatch(r"(\d+)\s*[-~–至]\s*(\d+)", token)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            for i in range(a, b + 1):
                seg = by_index.get(i)
                if seg:
                    ordered.append((seg["start"], seg["end"], i))
        elif token.isdigit():
            seg = by_index.get(int(token))
            if seg:
                ordered.append((seg["start"], seg["end"], seg["index"]))
    return ordered


def merged_output_name(ordered: list) -> str:
    idx = [i for _, _, i in ordered]
    first, last = idx[0], idx[-1]
    if len(idx) == last - first + 1:
        return f"merged_{first:03d}-{last:03d}.mp4"
    return f"merged_{first:03d}-{last:03d}_{len(idx)}seg.mp4"


def resolve_export_dir(cfg: dict, meta: dict, params: dict) -> Path:
    """按配置与请求参数算出本次导出的包目录。

    outputs：项目 outputs/ 下建用户命名的包（统一收口，方便整理拷贝）
    custom ：自定义目录下建同名的包
    包名：请求里的 package_name（用户填写）优先，否则用素材默认名。
    """
    folder = sanitize_package_name(
        params.get("package_name"), meta["id"], meta.get("name", "")
    )
    if cfg.get("export_mode") == "custom":
        base = Path(cfg.get("custom_dir") or DEFAULT_OUTPUT_ROOT).expanduser()
    else:
        base = DEFAULT_OUTPUT_ROOT
    return base / folder


def unique_package_dir(base_dir: Path) -> Path:
    """同名包已存在时自动追加序号（-2、-3…），绝不覆盖旧导出。"""
    if not base_dir.exists():
        return base_dir
    stem = base_dir.name
    for n in range(2, 1000):
        cand = base_dir.with_name(f"{stem}-{n}")
        if not cand.exists():
            return cand
    raise analyzer.AnalyzeError("同名导出包过多，请更换包名")


def export_target(meta: dict, params: dict, *, unique: bool = False) -> Path:
    """本次导出的目标包目录。

    请求里带了 export_mode / custom_dir / package_name 时优先使用
    （界面尚未保存的改动），否则回落到当前保存的配置。
    unique=True 时对已存在的同名包自动追加序号（实际导出用）。
    """
    cfg = load_config()
    mode = params.get("export_mode")
    if mode in ("outputs", "custom"):
        cfg = {
            **cfg,
            "export_mode": mode,
            "custom_dir": params.get("custom_dir") or cfg.get("custom_dir"),
        }
    target = resolve_export_dir(cfg, meta, params)
    return unique_package_dir(target) if unique else target


def export_encoding(params: dict) -> dict:
    """归一化画质参数，导出与体积估算共用同一套判断。"""
    try:
        crf = int(params.get("crf", analyzer.DEFAULT_CRF))
    except (TypeError, ValueError):
        crf = analyzer.DEFAULT_CRF
    # 限制在 0~28：0 为无损，其余为统一的 CRF 画质
    crf = max(0, min(28, crf))
    resolution = params.get("resolution") or "original"
    if resolution not in ("original", "1080p", "720p"):
        resolution = "original"
    # 默认原画质导出：直接复制视频流，画质与原片完全一致。
    # 只有用户主动选择重编码，或要求缩放分辨率时才走编码流程。
    use_copy = bool(params.get("stream_copy", True)) and resolution == "original"
    return {"crf": crf, "resolution": resolution, "use_copy": use_copy}


def export_selection(meta: dict, params: dict) -> dict:
    """解析本次导出的内容与片段，合并范围优先于勾选。导出与估算共用。"""
    segments = meta.get("segments") or []
    content = params.get("content") or "all"
    if content not in ("all", "keyframes", "clips"):
        raise analyzer.AnalyzeError("导出内容参数无效")
    do_keyframes = content in ("all", "keyframes")
    do_clips = content in ("all", "clips")
    merge_text = (params.get("merge") or "").strip()
    chosen = set(params.get("segments") or [])
    ordered_ranges = []
    clip_segments = []
    if do_clips:
        if merge_text:
            ordered_ranges = parse_merge_ranges(merge_text, segments)
            if not ordered_ranges:
                raise analyzer.AnalyzeError(
                    f"合并范围「{merge_text}」没有匹配到任何片段（共 {len(segments)} 段）"
                )
        else:
            clip_segments = [
                s for s in segments if (not chosen or s["index"] in chosen)
            ]
            if not clip_segments:
                raise analyzer.AnalyzeError("没有勾选要导出的片段")
    return {
        "content": content,
        "do_keyframes": do_keyframes,
        "do_clips": do_clips,
        "merge_text": merge_text,
        "chosen": chosen,
        "ordered_ranges": ordered_ranges,
        "clip_segments": clip_segments,
    }


def estimate_export_bytes(meta: dict, params: dict) -> int:
    """粗略估算本次导出会写入多少字节，用于导出前的磁盘空间校验。

    关键帧直接累加现有预览图大小；片段按源文件码率与导出时长估算，
    重编码体积无法精确预测，按 1.5 倍上限保守处理；流复制合并需要
    临时片段与合并结果同时存在，峰值按 2 倍计。最后留 5% 容器余量。
    """
    sel = export_selection(meta, params)
    enc = export_encoding(params)
    total = 0.0

    if sel["do_keyframes"]:
        # 与导出保持一致：勾选了片段时只统计这些段的关键帧
        chosen = sel["chosen"]
        for f in keyframe_dir(meta["id"]).glob("*.jpg"):
            if chosen and (not f.stem.isdigit() or int(f.stem) not in chosen):
                continue
            try:
                total += f.stat().st_size
            except OSError:
                continue

    if sel["do_clips"]:
        if sel["ordered_ranges"]:
            clip_duration = sum(max(0.0, e - s) for s, e, _ in sel["ordered_ranges"])
        else:
            clip_duration = sum(
                max(0.0, s.get("duration") or (s["end"] - s["start"]))
                for s in sel["clip_segments"]
            )
        src_size = int(meta.get("size") or 0)
        if not src_size:
            try:
                src_size = source_file(meta).stat().st_size
            except OSError:
                src_size = 0
        duration = float(meta.get("duration") or 0)
        if not src_size:
            clip_bytes = 0.0
        elif duration > 0:
            # 同一文件码率基本恒定，按时长比例估算最接近流复制结果
            clip_bytes = src_size * min(1.0, clip_duration / duration)
        else:
            clip_bytes = float(src_size)
        if not enc["use_copy"]:
            clip_bytes *= 1.5
        if sel["ordered_ranges"] and enc["use_copy"]:
            clip_bytes *= 2
        total += clip_bytes

    return int(total * 1.05)


def export_job(job_id: str, vid: str, params: dict) -> None:
    """导出任务：按画质 / 分辨率 / 勾选段 / 合并范围生成关键帧与片段。"""
    try:
        meta = load_meta(vid)
        segments = meta.get("segments") or []
        if not segments:
            raise analyzer.AnalyzeError("还没有切分结果，请先执行切分")
        src = source_file(meta)

        out_root = export_target(meta, params)
        space_check = check_output_dir(str(out_root))
        if not space_check["ok"]:
            raise analyzer.AnalyzeError(f"导出目录不可用：{space_check['message']}")

        # 编码参数与片段选择统一走 helper，保证实际导出与体积估算口径一致
        enc = export_encoding(params)
        crf, resolution, use_copy = enc["crf"], enc["resolution"], enc["use_copy"]
        sel = export_selection(meta, params)
        content = sel["content"]
        do_keyframes = sel["do_keyframes"]
        do_clips = sel["do_clips"]
        merge_text = sel["merge_text"]
        chosen = sel["chosen"]
        ordered_ranges = sel["ordered_ranges"]
        clip_segments = sel["clip_segments"]

        if "has_audio" not in meta:
            meta["has_audio"] = bool(analyzer.probe(src).get("has_audio"))
        has_audio = bool(meta.get("has_audio"))

        set_job(job_id, status="running", stage="准备导出", progress=0.02,
                phase="export")

        # 1) 关键帧：直接复制切分阶段生成好的预览图
        if do_keyframes:
            src_kf = keyframe_dir(vid)
            dst_kf = out_root / "keyframes"
            if dst_kf.exists():
                shutil.rmtree(dst_kf, ignore_errors=True)
            dst_kf.mkdir(parents=True, exist_ok=True)
            # 勾选了片段时只导出这些段的关键帧；未勾选（整片导出）才全部复制
            allowed = (
                {f"{s['index']:03d}.jpg" for s in segments if s["index"] in chosen}
                if chosen else None
            )
            for f in sorted(src_kf.glob("*.jpg")):
                if allowed is not None and f.name not in allowed:
                    continue
                shutil.copy2(f, dst_kf / f.name)
            set_job(job_id, progress=0.10, stage="关键帧已导出")

        # 2) 片段：逐段导出或合并导出
        if do_clips:
            dst_clips = out_root / "clips"
            if dst_clips.exists():
                shutil.rmtree(dst_clips, ignore_errors=True)
            dst_clips.mkdir(parents=True, exist_ok=True)
            for seg in segments:
                seg["clip"] = ""
            if ordered_ranges:
                name = merged_output_name(ordered_ranges)
                set_job(job_id, progress=0.15, stage=f"合并导出 {name}")
                if use_copy:
                    analyzer.export_merged_copy(
                        src, [(s, e) for s, e, _ in ordered_ranges], dst_clips / name
                    )
                else:
                    analyzer.export_merged(
                        src, [(s, e) for s, e, _ in ordered_ranges], dst_clips / name,
                        crf=crf, resolution=resolution, has_audio=has_audio,
                    )
                # 合并结果记到参与合并的第一段，便于前端定位
                first_index = ordered_ranges[0][2]
                for seg in segments:
                    if seg["index"] == first_index:
                        seg["clip"] = name
                set_job(job_id, progress=0.95, stage="合并导出完成")
            else:
                total = len(clip_segments)
                for k, seg in enumerate(clip_segments, start=1):
                    check_cancel(job_id)
                    name = f"{seg['index']:03d}.mp4"
                    set_job(job_id, progress=round(0.10 + 0.85 * (k - 1) / total, 4),
                            stage=f"导出片段 {k}/{total}")
                    if use_copy:
                        analyzer.export_clip_copy(
                            src, seg["start"], seg["end"], dst_clips / name
                        )
                    else:
                        analyzer.export_clip(
                            src, seg["start"], seg["end"], dst_clips / name,
                            crf=crf, resolution=resolution, has_audio=has_audio,
                        )
                    seg["clip"] = name
        else:
            set_job(job_id, progress=0.10, stage="关键帧已导出")

        meta.update({
            "segments": segments,
            "export_dir": str(out_root),
            "exported_at": time.time(),
            "export_params": {
                "content": content,
                "stream_copy": use_copy,
                "crf": crf,
                "resolution": resolution,
                "segments": sorted(chosen),
                "merge": merge_text,
            },
            "status": "exported",
        })
        save_meta(vid, meta)
        set_job(job_id, status="done", progress=1.0, stage="导出完成", phase="done",
                result={"output_dir": str(out_root), "segments": len(segments)})
    except JobCancelled:
        set_job(job_id, status="cancelled", stage="已取消", error=None)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        set_job(job_id, status="error", stage="导出失败", error=str(e))


def render_segments_job(job_id: str, vid: str, segments: list) -> None:
    """按人工编辑后的分段重建关键帧预览。

    当前版本的片段在导出时才生成，所以这里只重建关键帧缓存：
    不重新跑画面分析，边界完全以用户编辑为准。先清空旧关键帧再按新顺序
    三位编号重建，避免段数变少时残留旧文件。
    """
    try:
        d = VIDEOS_DIR / vid
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        src = source_file(meta)

        set_job(job_id, status="pending", stage="等待中", progress=0.0, phase="keyframes")
        check_cancel(job_id)
        with ANALYZE_LOCK:
            check_cancel(job_id)
            set_job(job_id, status="running", stage="准备关键帧",
                    progress=0.02, phase="keyframes")

            # 从这里开始不再响应取消：关键帧目录已经清空，中途停下会留下半成品
            kf_dir = keyframe_dir(vid)
            if kf_dir.exists():
                shutil.rmtree(kf_dir, ignore_errors=True)
            kf_dir.mkdir(parents=True, exist_ok=True)

            total = len(segments)
            kf_done = 0
            kf_lock = threading.Lock()

            def make_keyframe(seg: dict):
                nonlocal kf_done
                t = float(seg.get("kf_time") or (seg["start"] + seg["duration"] * 0.5))
                name = f"{seg['index']:03d}.jpg"
                ok = analyzer.extract_thumb(src, t, kf_dir / name, width=640)
                seg["keyframe"] = name if ok else ""
                seg["clip"] = ""
                with kf_lock:
                    kf_done += 1
                    set_job(job_id, progress=round(0.02 + 0.96 * kf_done / max(1, total), 4),
                            stage=f"提取关键帧 {kf_done}/{total}")

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(make_keyframe, segments))

            meta.update({
                "segments": segments,
                "status": "segmented",
                "edited_at": time.time(),
                # 分段变了，之前的导出结果不再对应当前分段
                "export_dir": "",
                "export_params": None,
                "exported_at": 0,
            })
            save_meta(vid, meta)
            set_job(job_id, status="done", progress=1.0, stage="完成", phase="done",
                    result={"segment_count": total})
    except JobCancelled:
        try:
            meta = json.loads((VIDEOS_DIR / vid / "meta.json").read_text(encoding="utf-8"))
            meta["status"] = "segmented" if meta.get("segments") else "imported"
            save_meta(vid, meta)
        except Exception:
            pass
        set_job(job_id, status="cancelled", stage="已取消", error=None)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        try:
            meta = json.loads((VIDEOS_DIR / vid / "meta.json").read_text(encoding="utf-8"))
            meta["status"] = "error"
            save_meta(vid, meta)
        except Exception:
            pass
        set_job(job_id, status="error", stage="处理失败", error=str(e))


# ---------------------------------------------------------------- API

class AnalyzeBody(BaseModel):
    """分析请求：通常只传预设 + 灵敏度，min_duration 可按需覆盖预设。"""
    preset: str = analyzer.DEFAULT_PRESET
    sensitivity: int = analyzer.DEFAULT_SENSITIVITY
    min_duration: Optional[float] = None


class SegmentItem(BaseModel):
    start: float
    end: float


class SegmentsBody(BaseModel):
    """人工编辑后的完整分段列表：按时间顺序、首尾相接。"""
    segments: List[SegmentItem]


class ConfigBody(BaseModel):
    export_mode: str = "subfolder"
    custom_dir: str = ""


class ImportBody(BaseModel):
    paths: list[str] = []


class PickBody(BaseModel):
    mode: str = "files"
    title: str = "选择视频"
    initial: str = ""


class ExportBody(BaseModel):
    content: str = "all"
    stream_copy: bool = True
    crf: int = 16
    resolution: str = "original"
    segments: list[int] = []
    merge: str = ""
    package_name: str = ""
    export_mode: Optional[str] = None
    custom_dir: str = ""


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": shutil.which(analyzer.FFMPEG) or "missing"}


@app.get("/api/config")
def get_config():
    """读取配置，同时返回导出目录可用状态、磁盘剩余空间和场景预设列表。

    前端因此不需要写死预设参数，预设调整后界面会自动跟上。
    """
    cfg = load_config()
    check = check_output_dir(cfg["custom_dir"])
    return {
        "export_mode": cfg["export_mode"],
        "custom_dir": cfg["custom_dir"],
        "default_custom_dir": str(DEFAULT_OUTPUT_ROOT),
        "writable": check["ok"],
        "free": check.get("free", 0),
        "message": check["message"],
        "presets": [
            {
                "id": key,
                "label": p["label"],
                "threshold": p["threshold"],
                "min_duration": p["min_duration"],
                "sample_fps": p["sample_fps"],
                "window": p["window"],
                "max_shift": p["max_shift"],
            }
            for key, p in analyzer.SCENE_PRESETS.items()
        ],
        "sensitivity_factors": analyzer.SENSITIVITY_FACTORS,
    }


@app.put("/api/config")
def update_config(body: ConfigBody):
    """保存导出位置到 config.json，自定义目录先校验可创建、可写入。"""
    mode = body.export_mode if body.export_mode in ("subfolder", "custom") else "subfolder"
    custom_dir = str(body.custom_dir or "").strip()
    if mode == "custom" or custom_dir:
        check = check_output_dir(custom_dir)
        if not check["ok"]:
            raise HTTPException(400, check["message"])
        custom_dir = check["path"]
    else:
        custom_dir = str(DEFAULT_OUTPUT_ROOT)
    with CONFIG_LOCK:
        save_config({"export_mode": mode, "custom_dir": custom_dir})
    return {"export_mode": mode, "custom_dir": custom_dir,
            "free": check_output_dir(custom_dir).get("free", 0), "message": "已保存"}


def _iter_video_metas():
    if not VIDEOS_DIR.exists():
        return
    for p in VIDEOS_DIR.iterdir():
        if not p.is_dir():
            continue
        meta_file = p / "meta.json"
        if not meta_file.exists():
            continue
        try:
            yield json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            continue


@app.get("/api/videos")
def list_videos():
    items = []
    for meta in _iter_video_metas():
        # 源文件不存在的素材不展示：预览/切分/导出全都不可用，留着只会刷 404。
        # 数据不动，引用的原文件若之后重新可达（如移动硬盘插回）会自动恢复显示。
        try:
            source_file(meta)
        except HTTPException:
            continue
        segs = meta.get("segments", [])
        items.append({
            "id": meta["id"],
            "name": meta["name"],
            "duration": meta["duration"],
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
            "fps": meta.get("fps", 0),
            "size": meta.get("size", 0),
            "status": meta.get("status", "imported"),
            "created_at": meta.get("created_at", 0),
            "segment_count": len(segs),
            "thumb": segs[0].get("keyframe", "") if segs else "",
            "has_thumb": thumb_path(meta["id"]).exists(),
            "source_path": meta.get("source_path", ""),
            "export_dir": meta.get("export_dir", ""),
        })
    items.sort(key=lambda x: x.get("created_at") or 0, reverse=True)
    return {"items": items}


def register_path_video(path: Path) -> dict:
    """登记一个视频素材：引用原文件，不复制、不分析。"""
    resolved = path.resolve()
    key = os.path.normcase(str(resolved))
    # 同一路径重复导入直接复用已有素材
    for meta in _iter_video_metas():
        sp = meta.get("source_path")
        if sp and os.path.normcase(str(Path(sp).resolve())) == key:
            return public_video(meta)
        if not sp:
            copied = VIDEOS_DIR / meta["id"] / meta.get("source", "")
            if copied.exists() and os.path.normcase(str(copied.resolve())) == key:
                return public_video(meta)

    info = analyzer.probe(resolved)
    vid = uuid.uuid4().hex[:12]
    (VIDEOS_DIR / vid).mkdir(parents=True, exist_ok=True)
    meta = {
        "id": vid,
        "name": resolved.name,
        "source_path": str(resolved),
        "duration": round(info["duration"], 3),
        "width": info["width"],
        "height": info["height"],
        "fps": info["fps"],
        "size": info["size"],
        "has_audio": bool(info.get("has_audio")),
        "created_at": time.time(),
        "status": "imported",
        "segments": [],
        "params": None,
        "export_dir": "",
    }
    save_meta(vid, meta)
    # 首帧缩略图懒生成失败不阻塞导入，前端会回退到占位图
    t = min(1.0, max(0.0, info["duration"] * 0.25))
    analyzer.extract_thumb(resolved, t, thumb_path(vid), width=320)
    return public_video(meta)


@app.post("/api/import")
def import_paths(body: ImportBody):
    """按路径导入：支持文件与文件夹，文件夹只扫描第一层视频。"""
    files = []
    errors = []
    for raw in body.paths or []:
        text = str(raw or "").strip().strip('"')
        if not text:
            continue
        p = Path(text).expanduser()
        if p.is_dir():
            for f in sorted(p.iterdir()):
                if f.is_file() and f.suffix.lower() in ALLOWED_EXT:
                    files.append(f)
        elif p.is_file():
            if p.suffix.lower() in ALLOWED_EXT:
                files.append(p)
            else:
                errors.append(f"{p.name}：不支持的视频格式")
        else:
            errors.append(f"{text}：路径不存在")

    items = []
    seen = set()
    for f in files:
        key = os.path.normcase(str(f.resolve()))
        if key in seen:
            continue
        seen.add(key)
        try:
            items.append(register_path_video(f))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{f.name}：{e}")
    return {"items": items, "errors": errors}


@app.post("/api/pick_dir")
def pick_dir(body: PickBody):
    """弹出系统文件 / 文件夹选择框（本地单机应用，由服务端桌面弹出）。

    mode=files 多选视频文件；mode=dir 选文件夹。返回选中的路径列表。
    """
    initial = str(body.initial or "").strip().strip('"')
    if not os.path.isdir(initial):
        initial = str(Path.home())
    title = body.title or "选择视频"
    if body.mode == "dir":
        script = (
            "import tkinter as tk\n"
            "from tkinter import filedialog\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "root.attributes('-topmost', True)\n"
            "root.update()\n"
            "p = filedialog.askdirectory(parent=root, title=%r, initialdir=%r)\n"
            "print(p or '')\n" % (title, initial)
        )
    else:
        script = (
            "import tkinter as tk\n"
            "from tkinter import filedialog\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "root.attributes('-topmost', True)\n"
            "root.update()\n"
            "paths = filedialog.askopenfilenames(parent=root, title=%r, initialdir=%r, "
            "filetypes=[('视频文件', '*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.mts *.mpg *.mpeg'), ('所有文件', '*.*')])\n"
            "print('\\n'.join(paths))\n" % (title, initial)
        )
    try:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, env=env,
            encoding="utf-8", errors="replace", timeout=600,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"打开选择框失败：{e}")
    lines = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
    if proc.returncode != 0 and not lines:
        err = (proc.stderr or "").strip().splitlines()
        raise HTTPException(500, "打开选择框失败：" + (err[-1] if err else "未知错误"))
    return {"paths": lines}


@app.post("/api/videos")
async def upload_video(
    file: UploadFile = File(...),
    preset: str = Form(analyzer.DEFAULT_PRESET),
    sensitivity: int = Form(analyzer.DEFAULT_SENSITIVITY),
    min_duration: Optional[float] = Form(None),
):
    """拖拽 / 粘贴导入：浏览器拿不到原始路径，复制一份到项目 media/imports。

    导入后不自动分析，由用户在前端选择要处理的素材后再执行切分。
    """
    original = file.filename or "video.mp4"
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"不支持的视频格式：{ext or '未知'}")

    vid = uuid.uuid4().hex[:12]
    d = VIDEOS_DIR / vid
    d.mkdir(parents=True, exist_ok=True)
    # 副本统一收口到 media/imports/{文件名}_{id前6位}{ext}，按目录分类管理
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(original).stem).strip(" .") or "video"
    dest = MEDIA_IMPORTS / f"{stem}_{vid[:6]}{ext}"
    # 先写 .part 临时文件，完整收完后再原子改名：
    # 这样上传中断不会留下"看起来像完整视频"的半成品；
    # 任何失败只删除本次新建的 vid 目录与临时文件，绝不触碰已有素材。
    part = dest.with_name(dest.name + ".part")

    size = 0
    try:
        with open(part, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                size += len(chunk)
        if size == 0:
            raise HTTPException(400, "上传的文件为空")
        part.replace(dest)
        info = analyzer.probe(dest)
    except HTTPException:
        part.unlink(missing_ok=True)
        shutil.rmtree(d, ignore_errors=True)
        raise
    except Exception as e:  # noqa: BLE001
        # 客户端断开、服务重启、磁盘写入失败等都会走到这里
        part.unlink(missing_ok=True)
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"上传中断或视频无法解析：{e}")

    meta = {
        "id": vid,
        "name": original,
        "source_path": str(dest),
        "duration": round(info["duration"], 3),
        "width": info["width"],
        "height": info["height"],
        "fps": info["fps"],
        "size": size,
        "has_audio": bool(info.get("has_audio")),
        "created_at": time.time(),
        "status": "imported",
        "segments": [],
        "params": None,
        "export_dir": "",
    }
    save_meta(vid, meta)
    t = min(1.0, max(0.0, info["duration"] * 0.25))
    analyzer.extract_thumb(dest, t, thumb_path(vid), width=320)
    return {"video": public_video(meta)}


@app.get("/api/videos/{vid}")
def get_video(vid: str):
    return public_video(load_meta(vid))


@app.get("/api/videos/{vid}/thumb")
def get_video_thumb(vid: str):
    """素材缩略图：首次访问时懒生成并缓存到项目内。"""
    video_dir(vid)
    thumb = thumb_path(vid)
    if not thumb.exists():
        meta = load_meta(vid)
        src = source_file(meta)
        t = min(1.0, max(0.0, (meta.get("duration") or 2) * 0.25))
        analyzer.extract_thumb(src, t, thumb, width=320)
    if not thumb.exists():
        raise HTTPException(404, "缩略图不可用")
    return FileResponse(thumb, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


# 导出目录里本工具生成的文件名规则：删除素材时只清理这些文件，其余一律保留
EXPORT_KEYFRAME_RE = re.compile(r"^\d{3,}\.jpg$")
EXPORT_CLIP_RE = re.compile(r"^(\d{3,}\.mp4|merged_.*\.mp4)$")


def cleanup_export_outputs(meta: dict) -> list:
    """删除素材时清理本工具生成的导出产物，绝不碰用户自己放进去的文件。

    只删除 keyframes/ 下数字命名的 jpg 与 clips/ 下数字命名的 mp4、
    merged_*.mp4；目录只有变空才会被移除。返回因含其他文件而保留下来的
    路径，供接口提示用户。
    """
    out = meta.get("export_dir")
    if not out:
        return []
    folder = Path(out)
    # 包名由用户命名，不再按固定模式校验；安全靠下面的白名单文件规则兜底
    kept = []
    for sub, pattern in (("keyframes", EXPORT_KEYFRAME_RE), ("clips", EXPORT_CLIP_RE)):
        sub_dir = folder / sub
        if not sub_dir.is_dir():
            continue
        for f in sub_dir.iterdir():
            if f.is_file() and pattern.match(f.name):
                try:
                    f.unlink()
                except OSError:
                    pass
        try:
            sub_dir.rmdir()
        except OSError:
            kept.append(str(sub_dir))
    try:
        folder.rmdir()
    except OSError:
        kept.append(str(folder))
    return kept


@app.delete("/api/videos/{vid}")
def delete_video(vid: str):
    meta = load_meta(vid)
    # 导出目录里只清理本工具生成的文件，用户放进去的内容原样保留
    kept = cleanup_export_outputs(meta)
    drop_video_jobs(vid)
    # 拖拽/粘贴导入的副本在 media/imports 下，属于本工具生成，随素材一起清理；
    # 路径引用的原文件绝不动
    sp = meta.get("source_path")
    if sp:
        try:
            copy_file = Path(sp).resolve()
            if copy_file.is_relative_to(MEDIA_IMPORTS.resolve()):
                copy_file.unlink(missing_ok=True)
        except OSError:
            pass
    shutil.rmtree(video_dir(vid), ignore_errors=True)
    return {"ok": True, "kept": kept}


@app.post("/api/videos/{vid}/analyze")
def start_analysis(vid: str, body: AnalyzeBody):
    meta = load_meta(vid)
    params = {
        "preset": body.preset,
        "sensitivity": body.sensitivity,
        "min_duration": body.min_duration,
    }
    meta["status"] = "analyzing"
    save_meta(vid, meta)
    job_id = create_job(vid)
    threading.Thread(target=analysis_job, args=(job_id, vid, params), daemon=True).start()
    return {"job_id": job_id}


@app.post("/api/videos/{vid}/export")
def start_export(vid: str, body: ExportBody):
    meta = load_meta(vid)
    if not meta.get("segments"):
        raise HTTPException(400, "还没有切分结果，请先执行切分")
    if body.content not in ("all", "keyframes", "clips"):
        raise HTTPException(400, "导出内容参数无效")
    params = {
        "content": body.content,
        "stream_copy": body.stream_copy,
        "crf": body.crf,
        "resolution": body.resolution,
        "segments": body.segments,
        "merge": body.merge,
        "package_name": body.package_name,
        "export_mode": body.export_mode,
        "custom_dir": body.custom_dir,
    }
    # 导出前先估算体积并检查目标磁盘空间，不够就直接拒绝，避免写满中途失败
    try:
        estimated = estimate_export_bytes(meta, params)
    except analyzer.AnalyzeError as e:
        raise HTTPException(400, str(e))
    # unique=True：同名包自动追加序号，最终包目录随任务写死，估算与实际一致
    try:
        target = export_target(meta, params, unique=True)
    except analyzer.AnalyzeError as e:
        raise HTTPException(400, str(e))
    check = check_output_dir(str(target), required_bytes=estimated)
    if not check["ok"]:
        raise HTTPException(400, check["message"])
    params["package_name"] = target.name
    params["export_mode"] = "custom" if target.parent != DEFAULT_OUTPUT_ROOT else "outputs"
    params["custom_dir"] = str(target.parent)
    job_id = create_job(vid, job_type="export", phase="export")
    threading.Thread(target=export_job, args=(job_id, vid, params), daemon=True).start()
    return {"job_id": job_id, "target": str(target)}


@app.post("/api/videos/{vid}/export/estimate")
def estimate_export(vid: str, body: ExportBody):
    """导出前的体积与磁盘剩余空间预估，供界面实时提示。"""
    meta = load_meta(vid)
    if not meta.get("segments"):
        raise HTTPException(400, "还没有切分结果，请先执行切分")
    params = {
        "content": body.content,
        "stream_copy": body.stream_copy,
        "crf": body.crf,
        "resolution": body.resolution,
        "segments": body.segments,
        "merge": body.merge,
        "package_name": body.package_name,
        "export_mode": body.export_mode,
        "custom_dir": body.custom_dir,
    }
    try:
        estimated = estimate_export_bytes(meta, params)
    except analyzer.AnalyzeError as e:
        raise HTTPException(400, str(e))
    target = export_target(meta, params)
    # 估算不建目录（create=False），否则会占掉用户想用的包名，实际导出被迫加序号
    check = check_output_dir(str(target), create=False)
    if not check["ok"]:
        return {
            "ok": False, "estimated": estimated, "free": 0, "enough": True,
            "target": str(target), "message": check["message"],
        }
    free = int(check.get("free", 0))
    # 体积或剩余空间未知时不做拦截，导出时后端仍会再校验一次
    enough = (not estimated) or (not free) or free >= estimated
    message = ""
    if not enough:
        message = (
            f"磁盘空间不足：预计需要约 {estimated / 1024 ** 3:.2f} GB，"
            f"当前剩余 {free / 1024 ** 3:.2f} GB"
        )
    return {
        "ok": True, "estimated": estimated, "free": free,
        "enough": enough, "target": str(target), "message": message,
    }


def _video_names() -> dict:
    """一次性读出所有视频名，任务窗口展示时直接带上视频名，前端不用再逐个查。"""
    names = {}
    if VIDEOS_DIR.exists():
        for d in VIDEOS_DIR.iterdir():
            p = d / "meta.json"
            if p.exists():
                try:
                    names[d.name] = json.loads(p.read_text(encoding="utf-8")).get("name")
                except Exception:
                    names[d.name] = None
    return names


def public_job(job: dict, names: Optional[dict] = None) -> dict:
    data = dict(job)
    if names is None:
        names = _video_names()
    data["video_name"] = names.get(job.get("video_id"))
    return data


@app.get("/api/jobs")
def list_jobs(status: Optional[str] = None, video_id: Optional[str] = None, limit: int = 0):
    """任务窗口的数据源：默认返回全部任务，按创建时间倒序。

    status 支持逗号分隔的多个状态（如 pending,running），limit 大于 0 时只取最新的若干条。
    """
    with JOBS_LOCK:
        items = [dict(j) for j in JOBS.values()]
    if status:
        wanted = {s.strip() for s in status.split(",") if s.strip()}
        items = [j for j in items if j.get("status") in wanted]
    if video_id:
        items = [j for j in items if j.get("video_id") == video_id]
    items.sort(key=lambda j: j.get("created_at") or 0, reverse=True)
    if limit > 0:
        items = items[:limit]
    names = _video_names()
    return {"items": [public_job(j, names) for j in items], "total": len(items)}


@app.post("/api/videos/{vid}/segments")
def apply_segments(vid: str, body: SegmentsBody):
    """应用人工编辑后的分段：校验边界后异步重建关键帧。

    前端只在用户点「应用修改」时调用，平时拖动切点都停留在本地草稿，
    避免频繁触发 ffmpeg 抽帧。片段在导出时按新分段生成。
    """
    meta = load_meta(vid)
    if not meta.get("segments"):
        raise HTTPException(400, "该素材还没有切分结果，请先执行切分")
    with JOBS_LOCK:
        busy = any(
            j.get("video_id") == vid and j.get("status") not in JOB_FINAL_STATUS
            for j in JOBS.values()
        )
    if meta.get("status") == "analyzing" or busy:
        raise HTTPException(409, "该素材有任务正在进行，请稍后再试")
    duration = float(meta.get("duration") or 0)
    segments = normalize_segments(
        body.segments, duration, meta.get("segments") or []
    )

    meta["status"] = "analyzing"
    save_meta(vid, meta)

    job_id = create_job(vid, "render", "keyframes")
    threading.Thread(target=render_segments_job, args=(job_id, vid, segments),
                     daemon=True).start()
    return {"job_id": job_id, "segment_count": len(segments)}


class KeyframeBody(BaseModel):
    """手动 K 帧：把某一段的关键帧时间点改到 time（秒）。"""
    time: float


@app.post("/api/videos/{vid}/segments/{index}/keyframe")
def set_segment_keyframe(vid: str, index: int, body: KeyframeBody):
    """手动 K 帧：在指定时间抽一帧作为该段关键帧，写回 kf_time。

    同步重抽单张图（毫秒级），不做成异步任务，前端拿到响应即可刷新缩略图。
    time 必须落在该段范围内。前端可配合逐帧步进（, / .）精确选帧。
    """
    meta = load_meta(vid)
    segments = meta.get("segments") or []
    seg = next((s for s in segments if s.get("index") == index), None)
    if seg is None:
        raise HTTPException(404, "分段不存在")
    t = float(body.time)
    if t < seg["start"] - 0.001 or t > seg["end"] + 0.001:
        raise HTTPException(400, "关键帧时间点必须落在该段范围内")
    if t < 0:
        raise HTTPException(400, "关键帧时间点非法")

    src = source_file(meta)
    kf_dir = keyframe_dir(vid)
    kf_dir.mkdir(parents=True, exist_ok=True)
    name = f"{index:03d}.jpg"
    ok = analyzer.extract_thumb(src, t, kf_dir / name, width=640)
    if not ok:
        raise HTTPException(500, "关键帧抽取失败")
    seg["keyframe"] = name
    seg["kf_time"] = round(max(0.0, t), 3)
    seg["kf_source"] = "manual"
    # 时间点变了，旧的片段产物不再对应：清掉 clip 指向
    seg["clip"] = ""
    meta["export_dir"] = ""
    meta["export_params"] = None
    meta["exported_at"] = 0
    save_meta(vid, meta)
    return {"segment": seg, "url": f"/api/videos/{vid}/keyframes/{name}"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        data = dict(job)
    return public_job(data)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    """请求取消任务：这里只打标记，由分析线程在下一个检查点自行中止。"""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        if job["status"] in JOB_FINAL_STATUS:
            raise HTTPException(409, f"任务已结束（{job['status']}），无法取消")
        if not job.get("cancel_requested"):
            job["cancel_requested"] = True
            job["stage"] = "正在取消"
            job["updated_at"] = time.time()
        data = dict(job)
    return {"ok": True, "job": public_job(data)}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    """从任务窗口移除一条已结束的任务记录。"""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        if job["status"] not in JOB_FINAL_STATUS:
            raise HTTPException(409, "任务尚未结束，请先取消再删除")
        del JOBS[job_id]
    return {"ok": True}


STRIP_FRAME_WIDTH = 384


def strip_dir(vid: str) -> Path:
    """时间轴画面条的采样帧缓存目录。

    宽度写进目录名：调整采样分辨率后旧缓存自动失效重建，
    无需手动清理。
    """
    return video_dir(vid) / f"strip_{STRIP_FRAME_WIDTH}"


@app.get("/api/videos/{vid}/strip")
def get_strip(vid: str, count: int = 16):
    """均匀采样帧：胶片条用的连续画面带，首次请求生成并缓存。"""
    meta = load_meta(vid)
    src = source_file(meta)
    duration = float(meta.get("duration") or 0)
    if duration <= 0:
        raise HTTPException(400, "视频时长未知，无法生成画面条")
    count = max(6, min(24, count))
    sdir = strip_dir(vid)
    existing = sorted(sdir.glob("*.jpg")) if sdir.is_dir() else []
    if len(existing) != count:
        # 数量不符（首次生成或请求密度不同）时重新采样
        if sdir.is_dir():
            shutil.rmtree(sdir, ignore_errors=True)
        sdir.mkdir(parents=True, exist_ok=True)
        # 旧版低分辨率缓存（strip/）不再使用，顺手清掉避免继续占空间
        shutil.rmtree(video_dir(vid) / "strip", ignore_errors=True)
        # 逐点快速定位抽帧：-ss 放在 -i 之前走关键帧 seek，
        # 4K 长视频也只需毫秒级定位，避免顺序解码整条时间线导致超时
        for i in range(count):
            t = (i + 0.5) * duration / count
            cmd = [
                analyzer.FFMPEG, "-y", "-v", "error",
                "-ss", f"{t:.3f}",
                "-i", str(src),
                "-frames:v", "1",
                "-vf", f"scale={STRIP_FRAME_WIDTH}:-2",
                "-q:v", "4",
                str(sdir / f"{i + 1:03d}.jpg"),
            ]
            try:
                subprocess.run(cmd, check=True, timeout=20,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except subprocess.CalledProcessError as e:
                msg = (e.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
                raise HTTPException(500, f"画面条生成失败：{msg[-1] if msg else e}")
            except subprocess.TimeoutExpired:
                raise HTTPException(500, f"画面条生成失败：第 {i + 1} 帧定位超时")
        existing = sorted(sdir.glob("*.jpg"))
    if not existing:
        raise HTTPException(500, "画面条生成失败")
    # 每帧中心对应的时间点
    frames = [
        {"t": round((i + 0.5) * duration / len(existing), 3), "name": f.name}
        for i, f in enumerate(existing)
    ]
    return {"duration": duration, "count": len(existing), "frames": frames}


@app.get("/api/videos/{vid}/strip/{name}")
def get_strip_frame(vid: str, name: str):
    video_dir(vid)
    if Path(name).name != name:
        raise HTTPException(400, "非法文件名")
    f = strip_dir(vid) / name
    if not f.exists():
        raise HTTPException(404, "画面条帧不存在")
    return FileResponse(f, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/videos/{vid}/keyframes/{name}")
def get_keyframe(vid: str, name: str):
    video_dir(vid)
    if Path(name).name != name:
        raise HTTPException(400, "非法文件名")
    f = keyframe_dir(vid) / name
    if not f.exists():
        # 兼容旧版本：关键帧曾直接写在输出目录里
        legacy = load_meta(vid).get("output_dir")
        if legacy:
            f = Path(legacy) / "keyframes" / name
    if not f.exists():
        raise HTTPException(404, "关键帧不存在")
    return FileResponse(f, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/api/videos/{vid}/clips/{name}", methods=["GET", "HEAD"])
def get_clip(vid: str, name: str, request: Request):
    meta = load_meta(vid)
    if Path(name).name != name:
        raise HTTPException(400, "非法文件名")
    out = meta.get("export_dir") or meta.get("output_dir")
    if not out:
        raise HTTPException(404, "尚未导出片段")
    f = Path(out) / "clips" / name
    if not f.exists():
        raise HTTPException(404, "片段不存在")
    return video_range_response(f, request)


@app.api_route("/api/videos/{vid}/file", methods=["GET", "HEAD"])
def get_video_file(vid: str, request: Request):
    p = source_file(load_meta(vid))
    return video_range_response(p, request)


# ---------------------------------------------------------------- 音频波形

WAVEFORM_BUCKETS = 2000


def waveform_cache_path(vid: str) -> Path:
    return VIDEOS_DIR / vid / "waveform.json"


def analyze_waveform(src: Path, duration: float) -> dict:
    """提取音频并压缩成固定数量的峰值，供时间轴绘制波形。

    以 8kHz 单声道读取 PCM，每个桶取绝对值峰值并归一化到 0~1。
    无音轨或解码失败都返回 has_audio=False，前端据此显示占位。
    """
    try:
        proc = subprocess.run(
            [analyzer.FFMPEG, "-v", "error", "-i", str(src), "-vn",
             "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=True, timeout=300,
        )
    except Exception:  # noqa: BLE001
        return {"has_audio": False, "peaks": [], "buckets": 0,
                "duration": round(float(duration or 0), 3)}
    raw = proc.stdout
    if not raw:
        return {"has_audio": False, "peaks": [], "buckets": 0,
                "duration": round(float(duration or 0), 3)}

    samples = np.frombuffer(raw, dtype=np.int16)
    total = len(samples)
    if total == 0:
        return {"has_audio": False, "peaks": [], "buckets": 0,
                "duration": round(float(duration or 0), 3)}

    buckets = min(WAVEFORM_BUCKETS, total)
    edges = np.linspace(0, total, buckets + 1).astype(int)
    peaks = []
    for i in range(buckets):
        # 转 float32 再取绝对值，避免 int16 最小值取负后溢出
        chunk = samples[edges[i]:edges[i + 1]].astype(np.float32)
        peaks.append(float(np.abs(chunk).max()) if chunk.size else 0.0)
    top = max(peaks) or 1.0
    peaks = [round(p / top, 3) for p in peaks]
    return {
        "has_audio": True,
        "peaks": peaks,
        "buckets": buckets,
        "duration": round(float(duration or 0), 3),
    }


@app.get("/api/videos/{vid}/waveform")
def get_waveform(vid: str):
    """返回时间轴波形数据；首次请求时提取并缓存，之后直接读缓存。"""
    meta = load_meta(vid)
    cache = waveform_cache_path(vid)
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8-sig"))
        except Exception:
            pass  # 缓存损坏时重新生成
    data = analyze_waveform(source_file(meta), meta.get("duration", 0))
    try:
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return data


@app.post("/api/videos/{vid}/open-folder")
def open_output_folder(vid: str):
    meta = load_meta(vid)
    out = meta.get("export_dir")
    if not out or not Path(out).exists():
        raise HTTPException(404, "导出文件夹还不存在，请先完成导出")
    try:
        os.startfile(out)  # noqa: S606 (仅本地工具，打开资源管理器)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"无法打开文件夹：{e}")
    return {"ok": True, "path": out}
