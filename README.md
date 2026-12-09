# Keyframe Studio

**中文** | [English](#english)

本地视频分镜与关键帧工具：自动场景切分、切点精修、关键帧提取与手动打帧、原画质片段导出与无损合并。基于 FastAPI + Vue 3 + FFmpeg，全部处理在本地完成，不上传任何文件。

## 功能特性

- **多种导入方式**：路径输入、「选择素材」（文件 / 文件夹）、拖拽、粘贴。路径导入只登记引用、不复制原文件；拖拽 / 粘贴的副本统一存放在 `media/imports/`
- **自动场景切分**：基于画面变化检测切点，提供「固定机位 / 手持跟拍 / 高速运动 / 多场景混剪」四种预设和 1–5 级灵敏度微调
- **切点逐帧精修**：自动切分后对每个切点做逐帧定位，关键帧打在画面变换那一刻；首段没有前一切换点，取段中点
- **手动 K 帧**：对自动结果不满意时，逐帧定位后按 `K`（或点「设为关键帧」）覆盖该段关键帧，图片即时刷新
- **变化曲线**：时间轴绘制画面变化强度曲线与关键帧标记，点击标记可直接定位
- **胶片条时间轴**：底部胶片条显示当前素材的 16 帧连续采样画面，切分后叠加各段边界；滚轮左右滑动，`Ctrl + 滚轮` 以鼠标位置为锚点缩放（0.4–6 倍），上边缘可拖拽调高
- **片段循环预览**：点击胶片条上的任一片段即循环播放该段；点「连续播放」退出单段循环
- **导出页悬停预览**：鼠标在片段卡片上左右移动，白线跟随定位并实时渲染该时刻画面（独立隐藏 video 解码，不干扰主播放器）
- **原画质导出（默认）**：直接复制视频流，不重新编码，画质与原片完全一致
- **重编码导出（可选）**：CRF 滑块（0–28）控制体积，0 为无损；所有片段与合并结果共用同一参数，整片画质统一
- **片段勾选与合并**：勾选任意片段逐段导出，或输入 `1-3,5,7-9` 按顺序合并为一个文件；关键帧随勾选同步过滤
- **分辨率缩放**：原始（不缩放）/ 1080p / 720p，等比缩放（需重编码）
- **导出前校验**：预估输出体积并检查目标磁盘剩余空间，不足时直接提示
- **命名导出包**：每次导出需填写包名并选择位置，首次选择后沿用；同名包自动追加序号，不覆盖已有结果

## 界面布局

- **顶栏**：品牌标识、FFmpeg 检测状态、导出入口
- **左侧图标栏**：素材 / 分镜 / 导出 / 任务 四个面板
- **中央预览**：原片播放、时间轴、变化曲线、处理进度
- **右侧属性面板**：随所选面板切换（导入设置、切分参数、导出选项、任务列表）
- **底部胶片条**：素材页显示素材卡片条；分镜页显示当前素材的连续采样画面带与分段边界

## 快捷键

| 按键 | 功能 |
| --- | --- |
| `空格` | 播放 / 暂停 |
| `J` / `L` | 后退 / 播放 |
| 按住 `→` | 临时 2 倍速播放，松开恢复原速 |
| `K` | 把当前位置设为当前片段的关键帧 |
| `,` / `.` | 后退 / 前进一帧 |
| `Esc` | 退出分段编辑模式 |
| `Ctrl + Z` / `Ctrl + Y` | 编辑模式下撤销 / 重做 |
| `Ctrl + 滚轮` | 在胶片条上缩放时间轴 |

## 快速开始

### 环境要求

- Python 3.9+
- Node.js 16+
- [FFmpeg](https://ffmpeg.org/)（需在 PATH 中，Windows 可用 `winget install Gyan.FFmpeg`）

### 安装与启动

```bash
# 后端
cd backend
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000

# 前端（另开终端）
cd frontend
npm install
npm run dev
```

浏览器访问 `http://localhost:5173`。

## 使用流程

1. **导入素材**：在素材页输入视频路径回车，或点击「选择素材」选择文件（Ctrl 多选）或文件夹（扫描第一层视频）；也可直接拖拽 / 粘贴
2. **场景切分**：在分镜页选择预设与灵敏度，点击切分；完成后切点自动精修，各段关键帧落在画面变换处
3. **检查与手动打帧**：在胶片条上点击片段循环预览，不满意时逐帧定位后按 `K` 覆盖关键帧
4. **导出**：在导出页选择导出内容（全部 / 仅关键帧 / 仅片段）、画质模式、分辨率；勾选片段或填写合并范围，填写包名并选择输出位置后导出
5. 在输出包中查看结果，或点「打开文件夹」

## 输出结构

```
outputs/
└── {包名}/
    ├── clips/        # 导出的片段（merged_*.mp4 为合并结果）
    └── keyframes/    # 各段关键帧图片
```

## 目录结构

```
Keyframe Studio/
├── backend/            # FastAPI 后端
│   ├── app.py          #   接口、任务、导入导出
│   └── analyzer.py     #   场景检测、切点精修、关键帧
├── frontend/           # Vue 3 前端
│   └── src/components/ #   播放器、时间轴、胶片条
│       └── panels/     #   素材 / 分镜 / 导出 / 任务面板
├── media/              # 素材与工程数据（不入库）
│   ├── imports/        #   拖拽/粘贴导入的视频副本
│   └── workspace/      #   每个素材的 meta / 缩略图 / 关键帧 / 采样帧缓存
├── outputs/            # 导出结果（不入库）
└── samples/            # 本地测试视频（不入库）
```

## 主要接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/videos` | 素材列表（源文件不可达的自动隐藏） |
| POST | `/api/import` | 按路径引用导入 |
| POST | `/api/pick_dir` | 打开系统文件 / 文件夹选择框 |
| POST | `/api/videos/{id}/analyze` | 自动切分（异步任务） |
| POST | `/api/videos/{id}/segments` | 应用人工调整后的分段 |
| POST | `/api/videos/{id}/segments/{index}/keyframe` | 手动指定某段关键帧 |
| POST | `/api/videos/{id}/export/estimate` | 预估导出体积并校验磁盘空间 |
| POST | `/api/videos/{id}/export` | 导出（片段 / 关键帧 / 合并） |
| GET | `/api/videos/{id}/strip` | 胶片条采样帧 |
| GET | `/api/jobs/{id}` | 任务进度查询 |

## 说明

- 路径导入仅登记引用，不复制原文件；拖拽 / 粘贴导入的副本存放在 `media/imports/`
- 原画质导出按关键帧对齐切点，片段边界可能存在小幅偏差；需要帧级精确切点时改用重编码导出
- 源文件不可达（移动硬盘 / 读卡器拔出）时素材暂时隐藏，重新接入后自动恢复，工程数据不会删除
- 场景检测基于亮度归一化的画面特征，纯亮度变化（黑场淡入淡出、黑→白）可能漏切
- 服务重启后会把中断的 `analyzing` 状态自动回滚为可操作状态，并清理源文件已丢失的复制导入素材
- 工程数据写入 `media/workspace/`，删除素材时只清理工具生成的文件，不影响导出目录中的其他内容

## 许可证

本项目基于 [GPL-3.0](LICENSE) 发布。

---

<a id="english"></a>

# Keyframe Studio (English)

A local video storyboard & keyframe tool: automatic scene detection, frame-accurate cut refinement, keyframe extraction with manual override, original-quality clip export and lossless merging. Built with FastAPI + Vue 3 + FFmpeg. Everything runs locally — no files are ever uploaded.

## Features

- **Flexible import**: path input, file / folder picker, drag & drop, clipboard paste. Path imports reference the original file in place; dropped files are copied into `media/imports/`
- **Automatic scene detection**: four presets (static camera / handheld / fast motion / montage) with a 1–5 sensitivity slider
- **Frame-accurate refinement**: every detected cut is refined frame by frame, so keyframes land exactly on the visual transition; the first segment uses its midpoint
- **Manual keyframes**: press `K` (or click "设为关键帧") after frame-stepping to override a segment's keyframe
- **Change curve**: the timeline visualizes scene-change intensity and keyframe markers
- **Filmstrip timeline**: 16 sampled frames of the current video, segment boundaries overlaid after splitting; scroll to pan, `Ctrl + wheel` to zoom (0.4–6×), drag the top edge to resize
- **Segment loop**: click any segment on the filmstrip to loop it; "连续播放" returns to continuous playback
- **Hover scrub preview**: moving the mouse across a clip card in the export panel shows the frame at that position with a white playhead line, decoded by a hidden video element
- **Original-quality export (default)**: stream copy, no re-encoding
- **Re-encode export (optional)**: CRF slider (0–28), 0 = lossless, identical parameters for all clips and merged output
- **Clip selection & merging**: export selected clips individually, or merge ranges like `1-3,5,7-9`; keyframe export follows the same selection
- **Resolution scaling**: original / 1080p / 720p (re-encode required)
- **Pre-export validation**: estimated output size and free-disk-space check
- **Named export packages**: name the package and pick a location; reused after the first export, same-name packages get an automatic suffix

## Requirements

Python 3.9+, Node.js 16+, [FFmpeg](https://ffmpeg.org/) on PATH (`winget install Gyan.FFmpeg` on Windows).

```bash
# Backend
cd backend
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000

# Frontend (another terminal)
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Usage

1. **Import** a video by path, file / folder picker, or drag & drop
2. **Split** in the storyboard panel with a preset and sensitivity; cuts are refined automatically
3. **Review** segments on the filmstrip (click to loop), override keyframes with `K` if needed
4. **Export** selected clips or merged ranges, choose content / quality / resolution, name the package and pick a location
5. Open the output folder

## Notes

- Path-imported media is referenced in place; drag-and-drop copies live under `media/imports/`
- Stream-copy export aligns cuts to keyframes, so boundaries may shift slightly; use re-encode mode for frame-accurate cuts
- Unreachable sources are hidden until the drive is reconnected; project data is preserved
- Scene detection is brightness-normalized, so pure luminance transitions (fade from/to black) may be missed
- On startup, interrupted `analyzing` states are rolled back automatically

## License

Released under the [GPL-3.0](LICENSE) license.
