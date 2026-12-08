"""
画面内容切分算法。

设计目标：
- 同一段画面内容保持为一段（如整段跑步）；
- 镜头晃动、明暗变化、人物小幅移动不产生切点；
- 不同场景（换机位/换画面内容）能准确切开。

做法：
1. 用 ffmpeg 以较低分辨率（160px 宽）和固定采样帧率抽帧；
2. 每帧压缩成 16x9 的低分辨率网格，并做两类归一化：
   - 亮度做均值/方差归一化 -> 抵抗整体明暗变化与对比度变化
   - 颜色去掉亮度分量、按色度总量归一化 -> 抵抗偏色/曝光变化
   这样得到的是"画面长什么样"的特征，而不是"画面有多亮"。
3. 距离度量时允许 ±2 格的小幅平移匹配（取多种位移下的最小差异），
   使镜头轻微晃动、手持抖动不产生明显差异。
4. 切点判定用"前后时间窗口的特征均值差异"：要求变化是持续的
   （切换后画面稳定地变成新的样子），而不是瞬间抖一下又回来。
5. 再叠加阈值、局部峰值、相对基线（变化幅度需显著高于本段背景波动）、
   最短段落时长等约束，避免碎段。
6. 场景预设（固定机位/手持跟拍/高速运动/多场景混剪）和灵敏度滑块
   只调整第 4、5 步里的阈值、窗口、平移容忍、采样率等参数，不改变算法本身。
"""

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import numpy as np

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
FRAME_W = 160

GRID_W, GRID_H = 16, 9      # 低分辨率网格：每帧压缩成 16x9 个色块
MAX_SHIFT = 2               # 平移匹配最大格数（默认值，实际由预设决定）
VERIFY_WINDOW = 3           # 持续性验证窗口帧数（默认值，实际由预设决定）

# ---------------------------------------------------------------------------
# 场景预设
#
# 预设并不改变检测算法，只是给同一套判定逻辑换一组"尺度"：
#   threshold    前后窗口画面差异超过该值才可能成为切点（越低越敏感）
#   min_duration 相邻两段允许的最短时长（秒），过小会产生碎段
#   sample_fps   每秒抽多少帧参与分析（越高边界越准，但更慢）
#   window       持续性验证窗口（帧），越大越能忽略短暂抖动/闪烁
#   max_shift    平移匹配允许的最大格数，越大越能吸收镜头晃动
#
# 四档的取舍：
#   static   固定机位：画面本身稳定，阈值可偏低，尽量抓住细节切换
#   handheld 手持跟拍：抖动多，加大窗口和平移容忍并抬高阈值，防止晃动被误切
#   fast     高速运动：画面本身变化剧烈，阈值最高，避免把运动当成换场景
#   montage  多场景混剪：切换多且快，阈值最低、窗口最小、最短段更短
# ---------------------------------------------------------------------------
SCENE_PRESETS = {
    "static": {
        "label": "固定机位",
        "threshold": 0.26, "min_duration": 1.0,
        "sample_fps": 3.0, "window": 3, "max_shift": 1,
    },
    "handheld": {
        "label": "手持跟拍",
        "threshold": 0.36, "min_duration": 1.5,
        "sample_fps": 3.0, "window": 4, "max_shift": 3,
    },
    "fast": {
        "label": "高速运动",
        "threshold": 0.45, "min_duration": 1.0,
        "sample_fps": 4.0, "window": 5, "max_shift": 3,
    },
    "montage": {
        "label": "多场景混剪",
        "threshold": 0.20, "min_duration": 0.8,
        "sample_fps": 4.0, "window": 2, "max_shift": 1,
    },
}
DEFAULT_PRESET = "static"

# 灵敏度滑块 1~5 对应的阈值系数：数值越大越敏感（阈值越低）。
# 滑块只做微调，场景差异主要由预设决定，避免用户两头互相打架。
SENSITIVITY_FACTORS = {1: 1.30, 2: 1.15, 3: 1.00, 4: 0.87, 5: 0.75}
DEFAULT_SENSITIVITY = 3


def resolve_params(preset: Optional[str] = None, sensitivity: Optional[int] = None,
                   min_duration: Optional[float] = None,
                   sample_fps: Optional[float] = None) -> dict:
    """把「场景预设 + 灵敏度滑块 + 少量手动覆盖」解析成实际参与计算的参数。

    界面上用户只需要选场景、拖灵敏度；真正保存下来的是这里算出的具体阈值，
    这样以后回看某次切分时，能准确知道当时用的是什么参数。
    """
    key = preset if preset in SCENE_PRESETS else DEFAULT_PRESET
    base = SCENE_PRESETS[key]

    try:
        s = int(sensitivity)
    except (TypeError, ValueError):
        s = DEFAULT_SENSITIVITY
    s = max(1, min(5, s))
    factor = SENSITIVITY_FACTORS[s]

    threshold = round(base["threshold"] * factor, 3)
    threshold = max(0.12, min(0.80, threshold))

    md = float(min_duration) if min_duration else float(base["min_duration"])
    md = max(0.3, min(60.0, md))

    fps = float(sample_fps) if sample_fps else float(base["sample_fps"])
    fps = max(1.0, min(10.0, fps))

    return {
        "preset": key,
        "preset_label": base["label"],
        "sensitivity": s,
        "threshold": threshold,
        "min_duration": md,
        "sample_fps": fps,
        "window": int(base["window"]),
        "max_shift": int(base["max_shift"]),
    }


class AnalyzeError(RuntimeError):
    pass


def _decode_err(out: bytes) -> str:
    return out.decode("utf-8", errors="replace").strip()


def probe(path: Path) -> dict:
    """读取视频基本信息。"""
    cmd = [
        FFPROBE, "-v", "error",
        "-show_entries", "stream=codec_type,width,height,avg_frame_rate,codec_name:format=duration,size",
        "-of", "json", str(path),
    ]
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as e:
        raise AnalyzeError(f"无法读取视频信息：{_decode_err(e.output)}") from e
    info = json.loads(_decode_err(out) or "{}")
    streams = info.get("streams") or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    if not video_streams:
        raise AnalyzeError("文件中没有视频流")
    st = video_streams[0]
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    width = int(st.get("width") or 0)
    height = int(st.get("height") or 0)
    fps_src = 0.0
    rate = st.get("avg_frame_rate") or "0/1"
    try:
        num, den = rate.split("/")
        if float(den):
            fps_src = float(num) / float(den)
    except Exception:
        pass
    dur = 0.0
    try:
        dur = float((info.get("format") or {}).get("duration") or 0)
    except Exception:
        dur = 0.0
    size = 0
    try:
        size = int((info.get("format") or {}).get("size") or 0)
    except Exception:
        size = 0
    if dur <= 0:
        raise AnalyzeError("无法读取视频时长")
    return {
        "width": width,
        "height": height,
        "duration": dur,
        "fps": round(fps_src, 3),
        "size": size,
        "codec": st.get("codec_name") or "",
        "has_audio": has_audio,
    }


def iter_frames(path: Path, fps: float):
    """按固定帧率抽帧，返回 (帧索引, RGB numpy 数组) 生成器。"""
    init = probe(path)
    w, h = init["width"], init["height"]
    out_h = int(round(h * FRAME_W / max(w, 1) / 2.0) * 2)
    out_h = max(2, min(out_h, 240))
    vf = f"fps={fps},scale={FRAME_W}:{out_h}:flags=bilinear"
    cmd = [
        FFMPEG, "-v", "error", "-i", str(path),
        "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        bufsize=FRAME_W * out_h * 3 * 4,
    )
    size = FRAME_W * out_h * 3
    idx = 0
    err = b""
    try:
        while True:
            buf = proc.stdout.read(size)
            if not buf or len(buf) < size:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(out_h, FRAME_W, 3)
            yield idx, frame
            idx += 1
    finally:
        if proc.stderr:
            err = proc.stderr.read()
            proc.stderr.close()
        if proc.stdout:
            proc.stdout.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if idx == 0 and proc.returncode not in (0, None):
            raise AnalyzeError(f"抽帧失败：{_decode_err(err)}")


def _block_mean(img: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """用积分图快速计算分块均值。"""
    ii = np.pad(img, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    h, w = img.shape
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    ys[-1] = h
    xs[-1] = w
    s = (
        ii[np.ix_(ys[1:], xs[1:])]
        - ii[np.ix_(ys[:-1], xs[1:])]
        - ii[np.ix_(ys[1:], xs[:-1])]
        + ii[np.ix_(ys[:-1], xs[:-1])]
    )
    area = np.diff(ys)[:, None] * np.diff(xs)[None, :]
    return s / np.maximum(area, 1)


def content_feature(frame: np.ndarray) -> np.ndarray:
    """把一帧压缩成 (9,16,3) 的归一化内容特征。

    为什么不用颜色直方图：直方图会丢失"东西在画面哪个位置"的信息，
    而且对整体曝光变化很敏感。这里保留 16x9 的空间网格，并做三重归一化：

    1. 亮度（结构）通道：减去均值、除以标准差
       -> 开灯/关灯、曝光变化、对比度变化都不改变这个通道；
    2. 色度通道：RGB 减去亮度得到 r-l / g-l
       -> 加性的明暗变化被完全抵消，只留下"颜色偏向"；
    3. 色度整体缩放归一化
       -> 整幅偏色、白平衡漂移带来的乘性变化被抵消。

    最终每一帧变成"画面的结构与配色长什么样"，与亮度绝对值无关。
    """
    h, w = frame.shape[:2]
    rows = max(1, min(GRID_H, h))
    cols = max(1, min(GRID_W, w))
    grid = np.stack(
        [_block_mean(frame[..., c].astype(np.float32), rows, cols) for c in range(3)],
        axis=-1,
    )
    lum = grid[..., 0] * 0.299 + grid[..., 1] * 0.587 + grid[..., 2] * 0.114
    mu = float(lum.mean())
    sd = float(lum.std()) + 1e-3
    lum_n = (lum - mu) / sd                 # 结构通道：对明暗/对比度不敏感
    cr = grid[..., 0] - lum                 # 红-亮度，抵消加性亮度变化
    cg = grid[..., 1] - lum                 # 绿-亮度
    cs = float(np.abs(cr).mean() + np.abs(cg).mean()) + 1e-3
    return np.stack([lum_n, cr / cs, cg / cs], axis=-1).astype(np.float32)


def feature_dist(a: np.ndarray, b: np.ndarray, max_shift: int = MAX_SHIFT) -> float:
    """两个内容特征的差异（0~1），允许小幅平移匹配以吸收镜头晃动。

    具体做法：把 b 在 ±max_shift 格范围内上下左右各挪一下，和 a 比较，
    取所有位移里差异最小的那个。含义是"如果只是画面整体移动了一点，
    就认为内容没变"。手持抖动通常正是这种情况。

    注意：平移匹配会低估真实切换的差异，所以切点还必须通过
    detect_cuts 里的"前后窗口持续性 + 局部峰值 + 相对基线"三重验证，
    不能只靠这一项。
    """
    if a.shape != b.shape:
        return 1.0
    H, W = a.shape[:2]
    ms = max(0, min(max_shift, H - 1, W - 1))
    best = float("inf")
    for dy in range(-ms, ms + 1):
        for dx in range(-ms, ms + 1):
            ay0, ay1 = max(0, dy), H + min(0, dy)
            by0, by1 = max(0, -dy), H + min(0, -dy)
            ax0, ax1 = max(0, dx), W + min(0, dx)
            bx0, bx1 = max(0, -dx), W + min(0, -dx)
            d = float(np.abs(a[ay0:ay1, ax0:ax1] - b[by0:by1, bx0:bx1]).mean())
            if d < best:
                best = d
    return best


def extract_features(path: Path, sample_fps: float,
                     on_progress: Optional[Callable[[float, str], None]] = None
                     ) -> Tuple[List[np.ndarray], dict]:
    info = probe(path)
    est_total = max(1, int(info["duration"] * sample_fps) + 1)
    feats: List[np.ndarray] = []
    for idx, frame in iter_frames(path, sample_fps):
        feats.append(content_feature(frame))
        if on_progress and idx % 15 == 0:
            p = 0.05 + 0.8 * min(1.0, (idx + 1) / est_total)
            on_progress(min(p, 0.85), f"分析画面 {idx + 1}/{est_total} 帧")
    if len(feats) < 2:
        raise AnalyzeError("视频太短，无法分析")
    return feats, info


def _window_diff(feats: List[np.ndarray], i: int, window: int,
                 max_shift: int = MAX_SHIFT) -> float:
    """比较切点候选 i 前后两个窗口的"平均画面"差异。

    为什么平均而不是只比相邻两帧：抖动/闪烁会让某一帧突变一下，
    但前几帧和后几帧的平均画面其实没变；真正的场景切换则会让
    切换后的平均画面稳定地变成另一种样子。这是抗抖动的核心。
    """
    n = len(feats)
    before = np.mean(feats[max(0, i - window):i], axis=0)
    after = np.mean(feats[i:min(n, i + window)], axis=0)
    return feature_dist(before, after, max_shift)


def detect_cuts(feats: List[np.ndarray], sample_fps: float, threshold: float,
                min_duration: float, window: int = VERIFY_WINDOW,
                max_shift: int = MAX_SHIFT) -> List[int]:
    """识别切点，返回切点所在的采样帧索引（该帧之前是一段，之后是新段）。

    判定分三步，缺一不可：
    1. 持续性门槛：前后窗口的平均画面差异 >= threshold；
    2. 局部峰值：必须是附近一段时间里差异最大的位置，避免在变化
       过程中反复触发；
    3. 相对基线：差异还要显著高于该时段自身的背景波动（2 倍中位数），
       这样运动剧烈的素材不会因为"一直很晃"就被切碎。

    最后用 min_duration 合并过近的切点，防止产生碎段。
    """
    n = len(feats)
    if n < 4:
        return []

    # 持续性差异：sustain[i] 表示"第 i 帧前后两个窗口差多少"
    sustain = np.zeros(n, dtype=np.float32)
    for i in range(1, n):
        sustain[i] = _window_diff(feats, i, window, max_shift)

    # 自适应基线：用局部中位数估计该时段的背景波动水平
    radius = max(6, int(round(3.0 * sample_fps)))
    candidates: List[Tuple[int, float]] = []
    for i in range(1, n - 1):
        v = float(sustain[i])
        if v < threshold:
            continue
        # 不是局部峰值就跳过（比较左右各一帧）
        if v < sustain[i - 1] and v < sustain[i + 1]:
            continue
        lo, hi = max(1, i - radius), min(n, i + radius + 1)
        left = sustain[lo:max(lo, i - 1)]
        right = sustain[min(hi, i + 2):hi]
        neigh = np.concatenate([left, right])
        base = float(np.median(neigh)) if neigh.size else 0.0
        # 变化必须显著高于本段背景波动，避免运动剧烈的素材被过度切分
        if v < max(threshold, base * 2.0):
            continue
        candidates.append((i, v))

    # 最小段落间隔：离得太近的切点只保留更强的一个
    min_gap = max(1, int(math.ceil(min_duration * sample_fps)))
    merged: List[Tuple[int, float]] = []
    for i, score in candidates:
        if merged and (i - merged[-1][0]) < min_gap:
            if score > merged[-1][1]:
                merged[-1] = (i, score)
        else:
            merged.append((i, score))
    return [i for i, _ in merged]


def detect_cuts_with_curve(feats: List[np.ndarray], sample_fps: float, threshold: float,
                           min_duration: float, window: int = VERIFY_WINDOW,
                           max_shift: int = MAX_SHIFT) -> Tuple[List[int], np.ndarray]:
    """同 detect_cuts，但额外返回逐帧的「画面变化强度」曲线。

    曲线用于前端把「算法在这里看到了多少变化」画到时间轴上（sustain 值），
    阈值线与曲线一对比，就能看出切点为什么在这里、哪里疑似漏切。
    """
    n = len(feats)
    if n < 4:
        return [], np.zeros(n, dtype=np.float32)

    sustain = np.zeros(n, dtype=np.float32)
    for i in range(1, n):
        sustain[i] = _window_diff(feats, i, window, max_shift)

    radius = max(6, int(round(3.0 * sample_fps)))
    candidates: List[Tuple[int, float]] = []
    for i in range(1, n - 1):
        v = float(sustain[i])
        if v < threshold:
            continue
        if v < sustain[i - 1] and v < sustain[i + 1]:
            continue
        lo, hi = max(1, i - radius), min(n, i + radius + 1)
        left = sustain[lo:max(lo, i - 1)]
        right = sustain[min(hi, i + 2):hi]
        neigh = np.concatenate([left, right])
        base = float(np.median(neigh)) if neigh.size else 0.0
        if v < max(threshold, base * 2.0):
            continue
        candidates.append((i, v))

    min_gap = max(1, int(math.ceil(min_duration * sample_fps)))
    merged: List[Tuple[int, float]] = []
    for i, score in candidates:
        if merged and (i - merged[-1][0]) < min_gap:
            if score > merged[-1][1]:
                merged[-1] = (i, score)
        else:
            merged.append((i, score))
    return [i for i, _ in merged], sustain


def refine_cuts(path: Path, rough_cuts_sec: List[float], src_fps: float,
                window_half: float = 0.5, max_shift: int = 1) -> List[float]:
    """把秒级粗切点精修到帧级。

    粗切点的分辨率是采样帧（3~4fps -> 0.25~0.33s），关键帧要打在「画面真正
    发生变化的那一刻」，这个误差不可接受。做法：对每个粗切点，在原视频里
    截取 [t-0.5s, t+0.5s] 区间、按原帧率抽帧，重新算相邻帧差异，取峰值帧
    作为精修后的切点时间。

    只用相邻两帧差、不用窗口均值：窗口均值会把切点前后各几帧平均掉，峰值
    被摊平、定位不准。精修阶段只求「差最大的那一帧」，这正是真正的切换帧。

    抽帧失败或区间太短时原样返回粗切点，不影响主流程。
    """
    if not rough_cuts_sec or src_fps <= 0:
        return list(rough_cuts_sec)

    refine_fps = min(30.0, max(8.0, src_fps))
    refined: List[float] = []
    for t in rough_cuts_sec:
        lo = max(0.0, t - window_half)
        hi = t + window_half
        feats: List[np.ndarray] = []
        try:
            # 以 lo 为起点抽帧，帧索引 i 对应时间 lo + i/refine_fps
            for _, frame in iter_frames_range(path, refine_fps, lo, hi):
                feats.append(content_feature(frame))
        except Exception:  # noqa: BLE001
            refined.append(t)
            continue
        if len(feats) < 3:
            refined.append(t)
            continue
        # 相邻帧差异曲线，找峰值
        diffs = [0.0] * len(feats)
        for i in range(1, len(feats)):
            diffs[i] = feature_dist(feats[i - 1], feats[i], max_shift)
        peak = max(range(1, len(diffs)), key=lambda i: diffs[i])
        # 切换帧是「变化后」的第一帧，即 peak 对应的那帧
        new_t = lo + peak / refine_fps
        # 精修结果必须落在视频内，且不能偏出粗切点太远
        new_t = max(0.0, min(new_t, hi))
        if abs(new_t - t) > window_half:
            new_t = t
        refined.append(round(new_t, 3))
    return refined


def iter_frames_range(path: Path, fps: float, start: float, end: float):
    """抽取 [start, end) 区间的帧，返回 (帧索引, RGB 数组) 生成器。

    与 iter_frames 相同的解码路径，只是限定起止时间；-ss 放在 -i 之前走
    关键帧快速定位，精修只需分析 1 秒片段，毫秒级完成。
    """
    init = probe(path)
    w, h = init["width"], init["height"]
    out_h = int(round(h * FRAME_W / max(w, 1) / 2.0) * 2)
    out_h = max(2, min(out_h, 240))
    vf = f"fps={fps},scale={FRAME_W}:{out_h}:flags=bilinear"
    cmd = [
        FFMPEG, "-v", "error",
        "-ss", f"{start:.3f}", "-i", str(path),
        "-t", f"{max(0.05, end - start):.3f}",
        "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        bufsize=FRAME_W * out_h * 3 * 4,
    )
    size = FRAME_W * out_h * 3
    idx = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if not buf or len(buf) < size:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(out_h, FRAME_W, 3)
            yield idx, frame
            idx += 1
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def analyze(path: Path, params: dict,
            on_progress: Optional[Callable[[float, str], None]] = None) -> dict:
    """完整分析流程：解析参数 -> 抽帧提特征 -> 判定切点 -> 精修切点 -> 生成段落。

    params 的两种写法：
      - 只给 preset / sensitivity，其余由预设解析；
      - 直接给 threshold / min_duration / sample_fps 覆盖预设值。
    返回的 params 是「实际生效」的完整参数，会随结果一起保存到 meta.json，
    方便之后复现同一段素材的切分结果。
    """
    resolved = resolve_params(
        preset=params.get("preset"),
        sensitivity=params.get("sensitivity"),
        min_duration=params.get("min_duration"),
        sample_fps=params.get("sample_fps"),
    )
    sample_fps = resolved["sample_fps"]
    min_duration = resolved["min_duration"]

    feats, info = extract_features(path, sample_fps, on_progress)
    if on_progress:
        on_progress(0.86, "识别段落边界")
    cuts, sustain = detect_cuts_with_curve(
        feats, sample_fps, resolved["threshold"], min_duration,
        window=resolved["window"], max_shift=resolved["max_shift"],
    )

    # 粗切点 -> 秒；再在原视频里做帧级精修
    rough_sec = [i / sample_fps for i in cuts]
    if on_progress:
        on_progress(0.88, "精修切点")
    cut_times = refine_cuts(path, rough_sec, info["fps"])

    if on_progress:
        on_progress(0.9, "整理段落")

    # 用精修后的时间构建分段边界：首尾为 0 / 时长，中间为精修切点
    duration = info["duration"]
    bounds = [0.0] + [t for t in cut_times] + [duration]
    segments = []
    for k in range(len(bounds) - 1):
        start = bounds[k]
        end = min(bounds[k + 1], duration)
        if end - start < 0.15:
            continue
        segments.append({
            "id": f"seg_{len(segments) + 1:03d}",
            "index": len(segments) + 1,
            "start": round(start, 3),
            "end": round(end, 3),
            "duration": round(end - start, 3),
            # 关键帧时间点：默认打在「切开的那个瞬间」= 本段起始帧。
            # 首段从 0 开始没有前一个切换，退回段中点。
            "kf_time": round(start if k > 0 else (start + (end - start) * 0.5), 3),
            "kf_source": "auto_cut" if k > 0 else "auto_mid",
            # 该段的画面变化强度（用于前端画变化曲线，按采样帧回放）
            "change_curve": [round(float(v), 4) for v in sustain] if k == 0 else [],
            "curve_fps": round(sample_fps, 3) if k == 0 else 0,
        })
    if not segments:
        raise AnalyzeError("未能生成有效段落")
    return {
        "segments": segments,
        "info": info,
        # 实际生效的完整参数（预设、灵敏度、阈值、窗口、平移容忍等）
        "params": resolved,
    }


def extract_thumb(path: Path, time_sec: float, out_path: Path, width: int = 400) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-ss", f"{max(0.0, time_sec):.3f}",
        "-i", str(path),
        "-frames:v", "1",
        "-vf", f"scale={width}:-2:flags=lanczos",
        "-q:v", "3",
        str(out_path),
    ]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return out_path.exists()
    except subprocess.CalledProcessError:
        return False


# 导出画质：统一用 CRF 数值控制，所有片段（含合并）共用同一套编码参数，
# 保证整片画质一致，不会出现一段清晰一段模糊的情况。
#   crf = 0  无损（qp 0），画质与原片一致，体积最大
#   crf 12~20 高质量区间，默认 16
#   crf 越大越省空间，但细节损失越多
DEFAULT_CRF = 16
RESOLUTION_HEIGHTS = {"1080p": 1080, "720p": 720}


def scale_filter(resolution: str) -> str:
    """按导出分辨率生成缩放滤镜；原始分辨率返回空串，保持画面不重采样。"""
    height = RESOLUTION_HEIGHTS.get(resolution)
    if not height:
        return ""
    return f"scale=-2:{height}:flags=lanczos"


def _encode_args(crf: int, has_audio: bool) -> List[str]:
    """视频 / 音频编码参数。缩放不在这里，调用方按单段或合并各自拼接。"""
    try:
        crf = int(crf)
    except (TypeError, ValueError):
        crf = DEFAULT_CRF
    crf = max(0, min(28, crf))
    if crf == 0:
        args = ["-c:v", "libx264", "-preset", "medium", "-qp", "0"]
    else:
        args = ["-c:v", "libx264", "-preset", "slow", "-crf", str(crf)]
    args += ["-pix_fmt", "yuv420p"]
    if has_audio:
        args += ["-c:a", "aac", "-b:a", "256k"]
    else:
        args += ["-an"]
    args += ["-movflags", "+faststart"]
    return args


def export_clip(path: Path, start: float, end: float, out_path: Path,
                crf: int = DEFAULT_CRF, resolution: str = "original",
                has_audio: bool = False) -> None:
    """精确导出 [start, end) 片段，按画质 / 分辨率参数重编码。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.05, end - start)
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-ss", f"{start:.3f}",
        "-i", str(path),
        "-t", f"{duration:.3f}",
    ]
    sf = scale_filter(resolution)
    if sf:
        cmd += ["-vf", sf]
    cmd += _encode_args(crf, has_audio)
    cmd.append(str(out_path))
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def export_merged(path: Path, ranges: List[tuple], out_path: Path,
                  crf: int = DEFAULT_CRF, resolution: str = "original",
                  has_audio: bool = False) -> None:
    """把多段按顺序合并导出为一个文件。

    用一次 filter_complex 完成截取 + 拼接 + 编码，避免中间文件二次压缩，
    合并结果与单段导出使用同一套画质参数，整片画质保持一致。
    """
    if not ranges:
        raise AnalyzeError("没有指定要合并的片段")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n = len(ranges)
    chains = []
    for i, (s, e) in enumerate(ranges):
        chains.append(
            f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]"
        )
        if has_audio:
            chains.append(
                f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]"
            )
    if has_audio:
        inputs = "".join(f"[v{i}][a{i}]" for i in range(n))
        chains.append(f"{inputs}concat=n={n}:v=1:a=1[vcat][acat]")
    else:
        inputs = "".join(f"[v{i}]" for i in range(n))
        chains.append(f"{inputs}concat=n={n}:v=1:a=0[vcat]")

    # 缩放在合并之后统一做一次，保证整段分辨率一致
    sf = scale_filter(resolution)
    if sf:
        chains.append(f"[vcat]{sf}[vout]")
    else:
        chains.append("[vcat]null[vout]")

    filter_complex = ";".join(chains)
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-i", str(path),
        "-filter_complex", filter_complex,
        "-map", "[vout]",
    ]
    if has_audio:
        cmd += ["-map", "[acat]"]
    cmd += _encode_args(crf, has_audio)
    cmd.append(str(out_path))
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def export_clip_copy(path: Path, start: float, end: float, out_path: Path) -> None:
    """原画质导出：直接复制音视频流，不重新编码，画质与原片完全一致。

    注意：流复制只能把切点对齐到就近关键帧，片段边界可能有小幅偏差；
    需要帧级精确切点时，应改用重编码导出。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.05, end - start)
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-ss", f"{start:.3f}",
        "-i", str(path),
        "-t", f"{duration:.3f}",
        "-c", "copy",
        "-avoid_negative_ts", "make_zero",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def export_merged_copy(path: Path, ranges: List[tuple], out_path: Path) -> None:
    """原画质合并：各段先流复制切出，再用 concat 无损拼接成一个文件。

    全程不重编码，因此合并后的画质同样与原片一致，也不会出现段间画质差异。
    """
    if not ranges:
        raise AnalyzeError("没有指定要合并的片段")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_path.parent / f".merge_{out_path.stem}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        parts = []
        for i, (s, e) in enumerate(ranges):
            part = tmp_dir / f"part_{i:03d}.mp4"
            export_clip_copy(path, s, e, part)
            parts.append(part)
        list_file = tmp_dir / "list.txt"
        list_file.write_text(
            "\n".join(f"file '{p.name}'" for p in parts), encoding="utf-8"
        )
        cmd = [
            FFMPEG, "-v", "error", "-y",
            "-f", "concat", "-safe", "0",
            "-i", list_file.name,
            "-c", "copy", "-movflags", "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, cwd=str(tmp_dir),
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def format_timecode(seconds: float) -> str:
    """00:01:23.456"""
    if seconds < 0:
        seconds = 0
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
