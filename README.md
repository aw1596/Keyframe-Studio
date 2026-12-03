# Keyframe Studio

**中文** | [English](#english)

本地视频分镜与关键帧工具：自动场景切分、关键帧提取、原画质片段导出与无损合并。基于 FastAPI + Vue 3 + FFmpeg，全部处理在本地完成，不上传任何文件。

![主界面](docs/screenshot.png)

## 功能特性

- **多种导入方式**：路径输入、选择文件 / 文件夹、拖拽、粘贴；路径导入直接引用原文件，不复制、秒完成
- **自动场景切分**：基于画面变化检测切割点，可调灵敏度，切分同时提取各段关键帧
- **关键帧预览**：分镜页逐段查看关键帧；导出页每个片段显示关键帧缩略图卡片，导前即可确认内容
- **原画质导出（默认）**：直接复制视频流，不重新编码，画质与原片完全一致、零损失
- **重编码导出（可选）**：CRF 滑块（0–28）控制体积，0 为无损；所有片段与合并结果共用同一参数，整片画质统一
- **片段勾选与合并**：勾选任意片段逐段导出，或输入 `1-3,5,7-9` 按顺序无损合并为一个文件
- **分辨率缩放**：原始（不缩放）/ 1080p / 720p，等比缩放

## 界面布局

- **顶栏**：品牌标识、ffmpeg 检测状态、导出入口
- **左侧图标栏**：素材 / 分镜 / 导出 / 任务 四个面板
- **中央预览**：原片播放、时间轴、处理进度
- **右侧属性面板**：随所选面板切换（导入设置、切分参数、导出选项、任务列表）
- **底部素材条**：横向卡片展示已导入素材，点击切换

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

1. **导入素材**：在素材页输入视频路径回车，或点击「选择文件…」/「选择文件夹…」，也可直接拖拽 / 粘贴
2. **场景切分**：在分镜页选择预设与灵敏度，点击切分；完成后查看各段关键帧
3. **导出**：在导出页选择导出内容（全部 / 仅关键帧 / 仅片段）、画质模式、分辨率；勾选片段或填写合并范围，点击导出
4. 打开输出文件夹查看结果

## 技术栈

| 层级 | 技术 |
| --- | --- |
| 后端 | Python · FastAPI · Uvicorn |
| 前端 | Vue 3 · Vite |
| 视频处理 | FFmpeg（场景检测、关键帧、流复制、filter_complex 合并） |

## 目录结构

```
Keyframe Studio/
├── backend/            # FastAPI 后端（切分、关键帧、导出）
├── frontend/           # Vue 3 前端
│   └── src/components/panels/   # 素材 / 分镜 / 导出 / 任务面板
├── docs/               # 截图等文档资源
└── samples/            # 本地测试视频（不入库）
```

## 说明

- 导入的素材仅登记路径引用，不会复制或修改原文件
- 原画质导出按关键帧对齐切点，片段边界可能存在小幅偏差；需要帧级精确切点时改用重编码导出
- 运行时缓存写入 `backend/data/`，删除素材即同步清理

## 许可证

本项目基于 [GPL-3.0](LICENSE) 发布。

---

<a id="english"></a>

# Keyframe Studio (English)

A local video storyboard & keyframe tool: automatic scene detection, keyframe extraction, original-quality clip export and lossless merging. Built with FastAPI + Vue 3 + FFmpeg. Everything runs locally — no files are ever uploaded.

![Screenshot](docs/screenshot.png)

## Features

- **Flexible import**: path input, file / folder picker, drag & drop, clipboard paste; path import references the original file — no copying, instant
- **Automatic scene detection**: splits at scene changes with adjustable sensitivity, extracting keyframes per segment
- **Keyframe preview**: browse keyframes per segment; every clip shows a keyframe thumbnail card before export
- **Original-quality export (default)**: stream copy with no re-encoding — output quality is identical to the source
- **Re-encode export (optional)**: CRF slider (0–28), 0 = lossless; all clips and merged output share the same encoding parameters for uniform quality
- **Clip selection & merging**: export selected clips individually, or merge ranges like `1-3,5,7-9` into one file losslessly
- **Resolution scaling**: original / 1080p / 720p, aspect preserved

## Getting Started

**Requirements**: Python 3.9+, Node.js 16+, [FFmpeg](https://ffmpeg.org/) on PATH (`winget install Gyan.FFmpeg` on Windows).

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

1. **Import** — type a video path, pick files / folder, or drag & drop
2. **Split** — choose preset & sensitivity, run scene detection
3. **Export** — choose content (all / keyframes only / clips only), quality mode, resolution; select clips or type a merge range
4. Open the output folder

## Tech Stack

| Layer | Tech |
| --- | --- |
| Backend | Python · FastAPI · Uvicorn |
| Frontend | Vue 3 · Vite |
| Video | FFmpeg (scene detection, keyframes, stream copy, filter_complex merge) |

## Notes

- Imported media is referenced in place; originals are never copied or modified
- Stream-copy export aligns cut points to keyframes, so boundaries may shift slightly; use re-encode mode for frame-accurate cuts
- Runtime cache lives in `backend/data/` and is cleaned up when a video is deleted

## License

Released under the [GPL-3.0](LICENSE) license.
