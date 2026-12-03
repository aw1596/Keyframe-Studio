<script setup>
import { reactive, computed, provide, onMounted, onBeforeUnmount } from 'vue'
import { api } from './api'
import TopBar from './components/TopBar.vue'
import LeftRail from './components/LeftRail.vue'
import PlayerStage from './components/PlayerStage.vue'
import Filmstrip from './components/Filmstrip.vue'
import MaterialPanel from './components/panels/MaterialPanel.vue'
import ShotPanel from './components/panels/ShotPanel.vue'
import ExportPanel from './components/panels/ExportPanel.vue'
import TasksPanel from './components/panels/TasksPanel.vue'

// 可导入的视频扩展名：拖拽 / 粘贴时只接收这些类型
const VIDEO_RE = /\.(mp4|mov|mkv|avi|webm|m4v|wmv|flv|ts|mts|m2ts|mpg|mpeg)$/i
const RUNNING = ['pending', 'running']
const TAB_TITLES = { media: '素材', shot: '分镜', export: '导出', tasks: '任务' }

// 单一状态对象：所有界面状态集中在这里，子组件通过 inject('app') 共享
const app = reactive({
  tab: 'media',
  videos: [],
  currentId: '',
  video: null,
  job: null,
  jobs: [],
  config: null,
  presets: [],
  sensitivityFactors: {},
  presetId: 'static',
  sensitivity: 3,
  inputPath: '',
  importing: false,
  importPct: 0,
  pickingDir: false,
  dragging: false,
  error: '',
  toastType: 'error',
  exportContent: 'all',
  exportCopy: true,
  exportCrf: 16,
  exportResolution: 'original',
  exportMode: 'subfolder',
  customDir: '',
  selectedSegments: [],
  mergeText: '',
  currentTime: 0,
  ffmpegOk: false,
  playerEl: null
})

// ---------------------------------------------------------------- 计算属性
app.segments = computed(() => (app.video && app.video.segments) || [])

// 当前素材是否有进行中的任务（切分 / 导出）
app.busy = computed(() =>
  app.jobs.some((j) => RUNNING.includes(j.status) && j.video_id === app.currentId)
)

app.processing = computed(
  () => app.busy || (app.video && app.video.status === 'analyzing')
)

app.progressPct = computed(() => Math.round((app.job && app.job.progress ? app.job.progress : 0) * 100))

app.currentSeg = computed(
  () => app.segments.find((s) => app.currentTime >= s.start && app.currentTime < s.end) || null
)

app.activeId = computed(() => (app.currentSeg ? app.currentSeg.id : ''))

app.fileUrl = computed(() => (app.currentId ? api.fileUrl(app.currentId) : ''))

app.tabTitle = computed(() => TAB_TITLES[app.tab] || '素材')

app.exportRootHint = computed(() => {
  if (app.exportMode === 'custom') {
    return app.customDir ? `输出到自定义目录：${app.customDir}` : '尚未选择自定义目录'
  }
  return '输出到原片所在目录下的子文件夹（keyframes/ 与 clips/）'
})

app.hasRunning = computed(() => app.jobs.some((j) => RUNNING.includes(j.status)))

// 简单解析合并表达式（如 1-3,5,7-9），只统计当前分段里真实存在的段号
function parseMerge(text, segs) {
  const valid = new Set((segs || []).map((s) => s.index))
  const picked = new Set()
  for (const raw of String(text || '').split(',')) {
    const part = raw.trim()
    if (!part) continue
    const range = part.match(/^(\d+)\s*-\s*(\d+)$/)
    if (range) {
      let a = Number(range[1])
      let b = Number(range[2])
      if (a > b) [a, b] = [b, a]
      for (let i = a; i <= b; i++) if (valid.has(i)) picked.add(i)
      continue
    }
    if (/^\d+$/.test(part)) {
      const n = Number(part)
      if (valid.has(n)) picked.add(n)
    }
  }
  return picked.size
}

app.mergeCount = computed(() => parseMerge(app.mergeText, app.segments))

// ---------------------------------------------------------------- 提示
let errorTimer = null
app.setError = (msg, type = 'error') => {
  if (errorTimer) { clearTimeout(errorTimer); errorTimer = null }
  app.toastType = type
  app.error = msg || ''
  if (msg) {
    errorTimer = setTimeout(() => { app.error = '' }, 4000)
  }
}

// ---------------------------------------------------------------- 配置 / 列表
app.loadConfig = async () => {
  try {
    const cfg = await api.getConfig()
    app.config = cfg
    app.presets = cfg.presets || []
    app.sensitivityFactors = cfg.sensitivity_factors || {}
    app.exportMode = cfg.export_mode || 'subfolder'
    app.customDir = cfg.custom_dir || ''
    if (app.presets.length && !app.presets.some((p) => p.id === app.presetId)) {
      app.presetId = app.presets[0].id
    }
  } catch (e) {
    app.setError(e.message)
  }
  // 引擎状态：后端返回 ffmpeg 可执行路径，缺失时为 "missing"
  try {
    const res = await fetch('/api/health')
    const data = await res.json()
    app.ffmpegOk = !!data.ffmpeg && data.ffmpeg !== 'missing'
  } catch (e) {
    app.ffmpegOk = false
  }
}

app.loadVideos = async () => {
  try {
    const res = await api.listVideos()
    app.videos = res.items || []
  } catch (e) {
    app.setError(e.message)
  }
}

app.loadVideo = async (id) => {
  try {
    const v = await api.getVideo(id)
    if (app.currentId !== id) return
    app.video = v
    // 刷新后默认勾选全部分段，导出面板直接可用
    app.selectedSegments = (v.segments || []).map((s) => s.index)
    if (v.params && v.params.preset && app.presets.some((p) => p.id === v.params.preset)) {
      app.presetId = v.params.preset
    }
    if (v.params && v.params.sensitivity) app.sensitivity = Number(v.params.sensitivity)
  } catch (e) {
    app.setError(e.message)
  }
}

app.selectVideo = async (id) => {
  if (!id) return
  if (id === app.currentId && app.video) return
  app.currentId = id
  app.video = null
  app.job = null
  app.currentTime = 0
  app.selectedSegments = []
  app.mergeText = ''
  await app.loadVideo(id)
}

// ---------------------------------------------------------------- 切分 / 导出
app.runAnalysis = async () => {
  if (!app.video) { app.setError('请先在「素材」中选择一个素材'); return }
  if (app.processing) return
  if (app.segments.length && !window.confirm('重新切分会覆盖当前分段，继续吗？')) return
  app.setError('')
  try {
    await api.analyze(app.video.id, { preset: app.presetId, sensitivity: app.sensitivity })
    app.startJobsPolling()
  } catch (e) {
    app.setError(e.message)
  }
}

app.runExport = async () => {
  if (!app.video) { app.setError('请先在「素材」中选择一个素材'); app.tab = 'media'; return }
  if (!app.segments.length) { app.setError('还没有切分结果，请先在「分镜」中执行切分'); app.tab = 'shot'; return }
  if (app.processing) return
  if (app.exportContent !== 'keyframes') {
    if (!app.selectedSegments.length && !String(app.mergeText || '').trim()) {
      app.setError('请至少勾选一个要导出的片段，或填写合并范围')
      return
    }
    if (String(app.mergeText || '').trim() && !app.mergeCount) {
      app.setError('合并范围没有匹配到任何片段，请检查格式，例如 1-3,5,7-9')
      return
    }
  }
  app.setError('')
  try {
    const cfg = app.config || {}
    const modeChanged = app.exportMode !== cfg.export_mode
    const dirChanged = String(app.customDir || '').trim() !== String(cfg.custom_dir || '').trim()
    if (modeChanged || dirChanged) {
      const saved = await api.saveConfig({ export_mode: app.exportMode, custom_dir: app.customDir })
      app.config = { ...(app.config || {}), export_mode: saved.export_mode, custom_dir: saved.custom_dir, free: saved.free }
      app.customDir = saved.custom_dir
    }
    await api.exportVideo(app.video.id, {
      content: app.exportContent,
      stream_copy: app.exportCopy,
      crf: app.exportCrf,
      resolution: app.exportResolution,
      segments: [...app.selectedSegments],
      merge: String(app.mergeText || '').trim()
    })
    app.startJobsPolling()
  } catch (e) {
    app.setError(e.message)
  }
}

// ---------------------------------------------------------------- 导入
app.importPaths = async (paths) => {
  const list = (paths || []).map((p) => String(p || '').trim()).filter(Boolean)
  if (!list.length) return
  app.importing = true
  app.importPct = 0
  try {
    const res = await api.importPaths(list)
    await app.loadVideos()
    const first = (res.items || [])[0]
    if (first && first.id) {
      await app.selectVideo(first.id)
      app.tab = 'media'
    }
    const errors = res.errors || []
    if (errors.length) app.setError(`部分文件导入失败：\n${errors.join('\n')}`)
    else app.setError(`已导入 ${(res.items || []).length} 个素材`, 'ok')
  } catch (e) {
    app.setError(e.message)
  } finally {
    app.importing = false
    app.importPct = 0
  }
}

app.pickPaths = async (mode = 'files', target = 'import') => {
  if (app.pickingDir) return
  app.pickingDir = true
  try {
    const isCustom = target === 'custom'
    const title = isCustom
      ? '选择输出文件夹'
      : (mode === 'files' ? '选择视频文件（可多选）' : '选择视频文件夹')
    const initial = isCustom ? app.customDir : app.inputPath
    const res = await api.pickDir(mode, title, initial || '')
    const paths = res.paths || []
    if (!paths.length) return
    if (isCustom) {
      app.customDir = paths[0]
      return
    }
    app.inputPath = paths[0]
    await app.importPaths(paths)
  } catch (e) {
    app.setError(e.message)
  } finally {
    app.pickingDir = false
  }
}

app.importPathInput = () => {
  const p = String(app.inputPath || '').trim()
  if (!p) { app.setError('请输入视频或文件夹路径'); return }
  app.importPaths([p])
}

// 拖拽 / 粘贴：只接收视频文件，逐个上传（后端会复制到项目目录）
app.uploadFiles = async (files) => {
  const list = Array.from(files || []).filter((f) => VIDEO_RE.test(f.name || ''))
  app.dragging = false
  if (!list.length) {
    app.setError('没有可导入的视频文件（支持 mp4 / mov / mkv / avi / webm 等）')
    return
  }
  app.importing = true
  app.importPct = 0
  let lastId = ''
  try {
    for (let i = 0; i < list.length; i++) {
      const res = await api.upload(list[i], (p) => {
        app.importPct = Math.round(((i + p) / list.length) * 100)
      })
      if (res && res.video && res.video.id) lastId = res.video.id
    }
    await app.loadVideos()
    if (lastId) {
      await app.selectVideo(lastId)
      app.tab = 'media'
    }
    app.setError(`已导入 ${list.length} 个素材`, 'ok')
  } catch (e) {
    app.setError(e.message)
  } finally {
    app.importing = false
    app.importPct = 0
  }
}

app.removeVideo = async (v) => {
  if (!v) return
  if (!window.confirm(`移除「${v.name}」？会同时删除已导出的文件夹（不会删除源视频）。`)) return
  try {
    const idx = app.videos.findIndex((x) => x.id === v.id)
    const wasCurrent = app.currentId === v.id
    await api.deleteVideo(v.id)
    await app.loadVideos()
    if (wasCurrent) {
      app.currentId = ''
      app.video = null
      app.job = null
      app.currentTime = 0
      app.selectedSegments = []
      const next = app.videos[Math.min(idx, app.videos.length - 1)] || null
      if (next) await app.selectVideo(next.id)
    }
  } catch (e) {
    app.setError(e.message)
  }
}

// ---------------------------------------------------------------- 任务轮询
let pollTimer = null
let prevStatus = new Map()
let refreshing = false

const isRunning = (j) => RUNNING.includes(j.status)

app.refreshJobs = async () => {
  if (refreshing) return
  refreshing = true
  try {
    const res = await api.listJobs('', 60)
    const items = res.items || []
    // 上一轮在跑、这一轮已结束的任务（包括在一轮间隔内就跑完的）
    const finished = items.filter((j) => {
      const prev = prevStatus.get(j.id)
      return prev && RUNNING.includes(prev) && !isRunning(j)
    })
    app.jobs = items
    app.job = items.find((j) => j.video_id === app.currentId && isRunning(j)) || null
    prevStatus = new Map(items.map((j) => [j.id, j.status]))
    if (finished.length) {
      await app.loadVideos()
      if (app.currentId && finished.some((j) => j.video_id === app.currentId)) {
        await app.loadVideo(app.currentId)
      }
      const failed = finished.find((j) => j.status === 'error' && j.video_id === app.currentId)
      if (failed) app.setError(failed.error || '任务处理失败')
    }
  } catch (e) {
    // 轮询失败不打断界面，下一轮再试
  } finally {
    refreshing = false
  }
}

app.stopJobsPolling = () => {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

app.startJobsPolling = () => {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    await app.refreshJobs()
    if (!app.jobs.some(isRunning)) app.stopJobsPolling()
  }, 1200)
  app.refreshJobs()
}

app.cancelJob = async (j) => {
  try {
    await api.cancelJob(j.id)
    await app.refreshJobs()
  } catch (e) {
    app.setError(e.message)
  }
}

app.deleteJob = async (j) => {
  try {
    await api.deleteJob(j.id)
    await app.refreshJobs()
  } catch (e) {
    app.setError(e.message)
  }
}

// ---------------------------------------------------------------- 播放 / 片段
app.seek = (seconds, keepPaused = false) => {
  const el = app.playerEl
  if (!el) return
  const limit = Math.max(0, ((app.video && app.video.duration) || 0) - 0.05)
  el.currentTime = Math.min(Math.max(0, Number(seconds) || 0), limit)
  if (keepPaused) el.pause()
  else el.play().catch(() => {})
}

app.seekSegment = (seg) => {
  if (seg) app.seek(seg.start + 0.02)
}

app.openClip = (seg) => {
  if (!seg || !seg.clip || !app.currentId) return
  window.open(api.clipUrl(app.currentId, seg.clip), '_blank')
}

app.openFolder = async () => {
  if (!app.currentId) return
  try {
    await api.openFolder(app.currentId)
  } catch (e) {
    app.setError(e.message)
  }
}

// ---------------------------------------------------------------- 片段勾选
app.toggleSegment = (index) => {
  const i = app.selectedSegments.indexOf(index)
  if (i >= 0) app.selectedSegments.splice(i, 1)
  else app.selectedSegments.push(index)
  app.selectedSegments.sort((a, b) => a - b)
}

app.selectAllSegments = () => {
  app.selectedSegments = app.segments.map((s) => s.index)
}

app.clearSegments = () => {
  app.selectedSegments = []
}

app.toggleTab = (tab) => {
  if (tab) app.tab = tab
}

// ---------------------------------------------------------------- 全局拖拽 / 粘贴
function hasFileDrag(dt) {
  if (!dt) return false
  if (!dt.types) return true
  return Array.from(dt.types).includes('Files')
}

function onDragEnter(e) {
  if (!hasFileDrag(e.dataTransfer)) return
  e.preventDefault()
  app.dragging = true
}

function onDragOver(e) {
  if (!hasFileDrag(e.dataTransfer)) return
  e.preventDefault()
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  app.dragging = true
}

function onDragLeave(e) {
  // 只有离开整个窗口时才收起提示
  if (e.relatedTarget) return
  app.dragging = false
}

function onDrop(e) {
  if (!e.dataTransfer) return
  e.preventDefault()
  app.dragging = false
  if (e.dataTransfer.files && e.dataTransfer.files.length) {
    app.uploadFiles(e.dataTransfer.files)
  }
}

function onPaste(e) {
  const cd = e.clipboardData
  const files = Array.from((cd && cd.files) || [])
  if (!files.some((f) => VIDEO_RE.test(f.name || ''))) return
  e.preventDefault()
  app.uploadFiles(files)
}

provide('app', app)

onMounted(async () => {
  await app.loadConfig()
  await app.loadVideos()
  if (app.videos.length) await app.selectVideo(app.videos[0].id)
  await app.refreshJobs()
  if (app.jobs.some(isRunning)) app.startJobsPolling()
  window.addEventListener('dragenter', onDragEnter)
  window.addEventListener('dragover', onDragOver)
  window.addEventListener('dragleave', onDragLeave)
  window.addEventListener('drop', onDrop)
  window.addEventListener('paste', onPaste)
})

onBeforeUnmount(() => {
  app.stopJobsPolling()
  if (errorTimer) { clearTimeout(errorTimer); errorTimer = null }
  window.removeEventListener('dragenter', onDragEnter)
  window.removeEventListener('dragover', onDragOver)
  window.removeEventListener('dragleave', onDragLeave)
  window.removeEventListener('drop', onDrop)
  window.removeEventListener('paste', onPaste)
})
</script>

<template>
  <TopBar />

  <div class="main">
    <LeftRail />
    <PlayerStage />
    <aside class="inspector">
      <div class="panel-head">{{ app.tabTitle }}</div>
      <MaterialPanel v-show="app.tab === 'media'" />
      <ShotPanel v-show="app.tab === 'shot'" />
      <ExportPanel v-show="app.tab === 'export'" />
      <TasksPanel v-show="app.tab === 'tasks'" />
    </aside>
  </div>

  <Filmstrip />

  <div v-if="app.dragging || app.importing" class="drop-overlay">
    <div class="drop-card">
      <div class="drop-title">{{ app.importing ? '正在导入视频…' : '松开鼠标导入视频' }}</div>
      <div class="drop-sub">
        {{ app.importing ? `已完成 ${app.importPct}%` : '支持 mp4 / mov / mkv / avi / webm，可一次拖入多个文件' }}
      </div>
      <div v-if="app.importing" class="drop-bar"><i :style="{ width: app.importPct + '%' }"></i></div>
    </div>
  </div>

  <div v-if="app.error" class="toast" :class="app.toastType">{{ app.error }}</div>
</template>

<style scoped>
.drop-bar {
  height: 6px;
  margin-top: 14px;
  border-radius: 999px;
  background: #0b0e14;
  overflow: hidden;
}

.drop-bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #4f8cff, #7b5cff);
  transition: width 0.25s ease;
}
</style>
