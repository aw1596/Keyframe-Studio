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
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

import analyzer

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
VIDEOS_DIR = DATA_DIR / "videos"
DEFAULT_OUTPUT_ROOT = BASE_DIR.parent / "outputs"
CONFIG_PATH = BASE_DIR.parent / "config.json"
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".mpg", ".mpeg"}
MEDIA_TYPES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".m4v": "video/mp4",
    ".ts": "video/mp2t", ".mts": "video/mp2t", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
}

app = FastAPI(title="Keyframe Studio", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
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
    return {"export_mode": "subfolder", "custom_dir": str(DEFAULT_OUTPUT_ROOT)}


def load_config() -> dict:
    cfg = _default_config()
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("export_mode") in ("subfolder", "custom"):
                    cfg["export_mode"] = data["export_mode"]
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


def check_output_dir(path_str: str, required_bytes: int = 0) -> dict:
    """校验输出目录是否可用：能创建、能写入、剩余空间是否够。

    不直接抛异常，而是返回结构化结果，方便接口把具体原因转成中文提示。
    真正的可写性通过写入并删除一个临时文件来确认，因为目录存在
    不代表有写权限（只读盘、网络盘、权限受限的目录都会在这里暴露）。
    """
    if not path_str or not str(path_str).strip():
        return {"ok": False, "message": "输出目录不能为空"}

    p = Path(str(path_str).strip()).expanduser()
    try:
        if not p.is_absolute():
            p = (BASE_DIR.parent / p).resolve()
        p.mkdir(parents=True, exist_ok=True)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "path": str(p), "message": f"无法创建目录：{e}"}

    probe = p / f".write_test_{uuid.uuid4().hex[:8]}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "path": str(p), "message": f"目录不可写：{e}"}

    try:
        free = int(shutil.disk_usage(str(p)).free)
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
    return json.loads(p.read_text(encoding="utf-8"))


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
    if not p.exists():
        raise HTTPException(404, f"源视频不存在：{p}")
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
    stem = Path(original_name).stem
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    stem = stem[:60] or "video"
    return f"{stem}_{vid[:6]}"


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
                check_cancel(job_id)
                mid = seg["start"] + seg["duration"] * 0.5
                name = f"{seg['index']:03d}.jpg"
                ok = analyzer.extract_thumb(src, mid, kf_dir / name, width=640)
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


def resolve_export_dir(cfg: dict, src: Path, meta: dict) -> Path:
    """按配置算出本次导出的素材文件夹。

    subfolder：原视频所在目录下建 {文件名}_{id}/
    custom   ：自定义目录下建 {文件名}_{id}/
    """
    folder = output_folder_name(meta["name"], meta["id"])
    if cfg.get("export_mode") == "custom":
        base = Path(cfg.get("custom_dir") or DEFAULT_OUTPUT_ROOT).expanduser()
    else:
        base = src.parent
    return base / folder


def export_job(job_id: str, vid: str, params: dict) -> None:
    """导出任务：按画质 / 分辨率 / 勾选段 / 合并范围生成关键帧与片段。"""
    try:
        meta = load_meta(vid)
        segments = meta.get("segments") or []
        if not segments:
            raise analyzer.AnalyzeError("还没有切分结果，请先执行切分")
        src = source_file(meta)

        cfg = load_config()
        out_root = resolve_export_dir(cfg, src, meta)
        space_check = check_output_dir(str(out_root))
        if not space_check["ok"]:
            raise analyzer.AnalyzeError(f"导出目录不可用：{space_check['message']}")

        content = params.get("content") or "all"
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

        if "has_audio" not in meta:
            meta["has_audio"] = bool(analyzer.probe(src).get("has_audio"))
        has_audio = bool(meta.get("has_audio"))

        do_keyframes = content in ("all", "keyframes")
        do_clips = content in ("all", "clips")

        # 先解析要导出的片段，合并范围优先于勾选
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

        set_job(job_id, status="running", stage="准备导出", progress=0.02,
                phase="export")

        # 1) 关键帧：直接复制切分阶段生成好的预览图
        if do_keyframes:
            src_kf = keyframe_dir(vid)
            dst_kf = out_root / "keyframes"
            if dst_kf.exists():
                shutil.rmtree(dst_kf, ignore_errors=True)
            dst_kf.mkdir(parents=True, exist_ok=True)
            for f in sorted(src_kf.glob("*.jpg")):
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


# ---------------------------------------------------------------- API

class AnalyzeBody(BaseModel):
    """分析请求：通常只传预设 + 灵敏度，min_duration 可按需覆盖预设。"""
    preset: str = analyzer.DEFAULT_PRESET
    sensitivity: int = analyzer.DEFAULT_SENSITIVITY
    min_duration: Optional[float] = None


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
    """拖拽 / 粘贴导入：浏览器拿不到原始路径，复制一份到项目 data 目录。

    导入后不自动分析，由用户在前端选择要处理的素材后再执行切分。
    """
    original = file.filename or "video.mp4"
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"不支持的视频格式：{ext or '未知'}")

    vid = uuid.uuid4().hex[:12]
    d = VIDEOS_DIR / vid
    d.mkdir(parents=True, exist_ok=True)
    source_name = f"source{ext}"
    dest = d / source_name
    # 先写 .part 临时文件，完整收完后再原子改名：
    # 这样上传中断不会留下"看起来像完整视频"的半成品；
    # 任何失败只删除本次新建的 vid 目录，绝不触碰已有素材。
    part = d / (source_name + ".part")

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
        shutil.rmtree(d, ignore_errors=True)
        raise
    except Exception as e:  # noqa: BLE001
        # 客户端断开、服务重启、磁盘写入失败等都会走到这里
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"上传中断或视频无法解析：{e}")

    meta = {
        "id": vid,
        "name": original,
        "source": source_name,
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


@app.delete("/api/videos/{vid}")
def delete_video(vid: str):
    meta = load_meta(vid)
    out = meta.get("export_dir")
    if out:
        # 只删除本工具生成的那个素材子文件夹，避免误删用户自选目录里的其他内容
        out_path = Path(out).resolve()
        folder = output_folder_name(meta["name"], vid)
        if out_path.name == folder:
            shutil.rmtree(out_path, ignore_errors=True)
    drop_video_jobs(vid)
    # 引用式导入不删除源视频；项目目录里的复制文件随目录一起清理
    shutil.rmtree(video_dir(vid), ignore_errors=True)
    return {"ok": True}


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
    }
    job_id = create_job(vid, job_type="export", phase="export")
    threading.Thread(target=export_job, args=(job_id, vid, params), daemon=True).start()
    return {"job_id": job_id}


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
