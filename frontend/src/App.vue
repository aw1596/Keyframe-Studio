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
  // 切点编辑：编辑期间 segments 用 draftSegments，点「应用修改」才写回后端
  editMode: false,
  draftSegments: [],
  editHistory: [],
  editRedo: [],
  applying: false,
  exportContent: 'all',
  exportCopy: true,
  exportCrf: 16,
  exportResolution: 'original',
  exportMode: 'outputs',
  customDir: '',
  packageName: '',
  selectedSegments: [],
  mergeText: '',
  currentTime: 0,
  // 预览：playing 由 video 的 play/pause 事件驱动；previewSegId 为被选中循环的段
  playing: false,
  previewSegId: '',
  waveform: null,
  waveformLoading: false,
  ffmpegOk: false,
  playerEl: null
})

// ---------------------------------------------------------------- 计算属性
// 编辑期间对外暴露草稿，时间轴 / 卡片 / 播放器高亮都基于同一份数据
app.segments = computed(() => {
  if (app.editMode) return app.draftSegments
  return (app.video && app.video.segments) || []
})

// 草稿与已保存分段的边界是否不同（段数变化也算）
app.dirty = computed(() => {
  if (!app.editMode) return false
  const orig = (app.video && app.video.segments) || []
  const cur = app.draftSegments
  if (cur.length !== orig.length) return true
  return cur.some(
    (s, i) => Math.abs(s.start - orig[i].start) > 0.001 || Math.abs(s.end - orig[i].end) > 0.001
  )
})

app.canEditSegments = computed(() => app.editMode && !!app.video && !app.processing)

// 当前素材是否有进行中的任务（切分 / 导出）
app.busy = computed(() =>
  app.jobs.some((j) => RUNNING.includes(j.status) && j.video_id === app.currentId)
)

app.processing = computed(
  () => app.applying || app.busy || (app.video && app.video.status === 'analyzing')
)

app.progressPct = computed(() => Math.round((app.job && app.job.progress ? app.job.progress : 0) * 100))

app.currentSeg = computed(
  () => app.segments.find((s) => app.currentTime >= s.start && app.currentTime < s.end) || null
)

// 被选中循环预览的段；卡片高亮优先跟随它
app.previewSeg = computed(
  () => app.segments.find((s) => s.id === app.previewSegId) || null
)

app.activeId = computed(
  () => app.previewSegId || (app.currentSeg ? app.currentSeg.id : '')
)

app.fileUrl = computed(() => (app.currentId ? api.fileUrl(app.currentId) : ''))

app.tabTitle = computed(() => TAB_TITLES[app.tab] || '素材')

app.exportRootHint = computed(() => {
  const pkg = String(app.packageName || '').trim()
  if (app.exportMode === 'custom') {
    return app.customDir
      ? `输出到 ${app.customDir}\\${pkg || '(包名)'}（clips/ 与 keyframes/）`
      : '尚未选择自定义目录'
  }
  return `输出到项目 outputs\\${pkg || '(包名)'}（clips/ 与 keyframes/）`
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
    // 输出位置按用户要求不跨启动记忆：每次启动第一次导出时重新选择，
    // 选定后本会话内沿用（customDir 只存在前端内存里）
    app.exportMode = 'outputs'
    app.customDir = ''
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
    // 编辑中没有未保存修改时跟随最新分段；有修改则保留草稿，避免任务刷新冲掉编辑
    if (app.editMode && !app.dirty) app.resetSegDraft()
    // 分段变化后旧的预览选中可能已经不存在
    if (app.previewSegId && !(v.segments || []).some((s) => s.id === app.previewSegId)) {
      app.previewSegId = ''
    }
    app.loadWaveform(id)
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
  if (app.editMode) {
    if (app.dirty && !window.confirm('当前有未应用的切点修改，切换后将丢失，继续吗？')) return
    app.exitSegEdit(true)
  }
  app.currentId = id
  app.video = null
  app.job = null
  app.currentTime = 0
  app.selectedSegments = []
  app.mergeText = ''
  app.previewSegId = ''
  app.waveform = null
  app.playing = false
  // 每次导出需要用户命名包：切换素材时预填素材名作为默认包名，可手动修改
  const meta = app.videos.find((v) => v.id === id)
  if (meta) {
    app.packageName = String(meta.name || '').replace(/\.[^.]+$/, '').replace(/[<>:"/\\|?*]/g, '_')
  }
  await app.loadVideo(id)
}

// ---------------------------------------------------------------- 切分 / 导出
app.runAnalysis = async () => {
  if (!app.video) { app.setError('请先在「素材」中选择一个素材'); return }
  if (app.processing) return
  if (app.segments.length && !window.confirm('重新切分会覆盖当前分段，继续吗？')) return
  if (app.editMode) app.exitSegEdit(true)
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
  if (app.dirty) { app.setError('有未应用的切点修改，请先应用或放弃修改再导出'); app.tab = 'shot'; return }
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
    await api.exportVideo(app.video.id, {
      content: app.exportContent,
      stream_copy: app.exportCopy,
      crf: app.exportCrf,
      resolution: app.exportResolution,
      segments: [...app.selectedSegments],
      merge: String(app.mergeText || '').trim(),
      package_name: String(app.packageName || '').trim(),
      export_mode: app.exportMode,
      custom_dir: String(app.customDir || '').trim()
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
    // 导入后输入框只保留文件夹路径，不显示具体视频名：
    // 方便继续导入同一目录下的其他视频
    app.inputPath =
      mode === 'files' ? String(paths[0]).replace(/[\\/][^\\/]*$/, '') : paths[0]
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
  if (app.editMode && app.currentId === v.id && app.dirty) {
    if (!window.confirm('当前有未应用的切点修改，删除后将丢失，继续吗？')) return
  }
  if (app.editMode && app.currentId === v.id) app.exitSegEdit(true)
  if (!window.confirm(`移除「${v.name}」？会清理本工具导出的关键帧与片段，不会删除源视频，也不会动导出目录里的其他文件。`)) return
  try {
    const idx = app.videos.findIndex((x) => x.id === v.id)
    const wasCurrent = app.currentId === v.id
    const res = await api.deleteVideo(v.id)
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
    // 导出目录里还有用户自己的文件时，明确告知已保留的位置
    if (res && res.kept && res.kept.length) {
      app.setError(`素材已移除；导出目录中的其他文件已保留：${res.kept[0]}`, 'ok')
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
    // 任务列表刷新到即说明应用请求已落地，解除提交中的锁定（后续由 status/jobs 接管）
    if (app.applying) app.applying = false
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

// ---------------------------------------------------------------- 切点编辑
// 所有拖动 / 拆分 / 合并只改本地草稿，点「应用修改」才提交后端重建关键帧
const MIN_SEG = 0.2
const round3 = (v) => Math.round(v * 1000) / 1000
const cloneSegs = (list) => (list || []).map((s) => ({ ...s }))
// 一次拖动只记一步历史，松手后撤销能整段回退
let segDragSnapshot = null

app.minSeg = MIN_SEG

// 草稿段被拆分/合并后，关键帧时间点要跟着段起点走（后端应用时也是这么落位的），
// 否则标记线会停在旧位置，看着像段边界和关键帧对不上。
const resetKf = (seg, start) => ({ ...seg, kf_time: start, kf_source: 'auto_cut' })

app.resetSegDraft = () => {
  app.draftSegments = cloneSegs((app.video && app.video.segments) || [])
  app.editHistory = []
  app.editRedo = []
  segDragSnapshot = null
}

app.startSegEdit = () => {
  if (!app.video || app.processing || !app.segments.length) return
  app.resetSegDraft()
  app.editMode = true
}

// force=true 表示调用方已经确认过，不再弹确认框
app.exitSegEdit = (force = false) => {
  if (!app.editMode) return
  if (!force && app.dirty && !window.confirm('放弃未应用的切点修改？')) return
  app.editMode = false
  app.draftSegments = []
  app.editHistory = []
  app.editRedo = []
  segDragSnapshot = null
}

app.pushSegHistory = () => {
  app.editHistory.push(cloneSegs(app.draftSegments))
  if (app.editHistory.length > 50) app.editHistory.shift()
  app.editRedo = []
}

app.beginBoundaryDrag = () => {
  if (!app.editMode) return
  segDragSnapshot = cloneSegs(app.draftSegments)
}

app.moveBoundary = (i, time) => {
  if (!app.editMode) return
  const segs = app.draftSegments
  const a = segs[i]
  const b = segs[i + 1]
  if (!a || !b) return
  if (segDragSnapshot) {
    app.editHistory.push(segDragSnapshot)
    if (app.editHistory.length > 50) app.editHistory.shift()
    app.editRedo = []
    segDragSnapshot = null
  }
  const lo = a.start + MIN_SEG
  const hi = b.end - MIN_SEG
  if (hi <= lo) return
  const t = round3(Math.min(hi, Math.max(lo, Number(time) || 0)))
  if (Math.abs(t - a.end) < 0.001) return
  segs.splice(i, 1, { ...a, end: t, duration: round3(t - a.start), keyframe: '', clip: '' })
  segs.splice(i + 1, 1, resetKf({ ...b, start: t, duration: round3(b.end - t), keyframe: '', clip: '' }, t))
}

function renumberDraft() {
  app.draftSegments.forEach((seg, i) => { seg.index = i + 1 })
}

// 在 time 处新增切点，把所在段拆成两段
app.splitAt = (time) => {
  if (!app.editMode) return
  const segs = app.draftSegments
  const i = segs.findIndex((s) => time > s.start + MIN_SEG && time < s.end - MIN_SEG)
  if (i < 0) return
  app.pushSegHistory()
  const seg = segs[i]
  const t = round3(time)
  const left = { ...seg, end: t, duration: round3(t - seg.start), keyframe: '', clip: '' }
  const right = resetKf({
    id: `seg_e${Date.now().toString(36)}${i}`,
    index: 0,
    start: t,
    end: seg.end,
    duration: round3(seg.end - t),
    keyframe: '',
    clip: ''
  }, t)
  segs.splice(i, 1, left, right)
  renumberDraft()
}

// 删除第 i 个切点，把两侧段合并
app.mergeBoundary = (i) => {
  if (!app.editMode) return
  const segs = app.draftSegments
  const a = segs[i]
  const b = segs[i + 1]
  if (!a || !b) return
  app.pushSegHistory()
  segs.splice(i, 2, resetKf({ ...a, end: b.end, duration: round3(b.end - a.start), keyframe: '', clip: '' }, a.start))
  renumberDraft()
}

app.splitSegment = (seg) => {
  if (seg) app.splitAt(seg.start + seg.duration / 2)
}

app.mergeSegment = (seg) => {
  if (!seg || app.draftSegments.length < 2) return
  const i = app.draftSegments.findIndex((s) => s.id === seg.id)
  if (i < 0) return
  app.mergeBoundary(i < app.draftSegments.length - 1 ? i : i - 1)
}

app.undoEdit = () => {
  if (!app.editMode || !app.editHistory.length) return
  app.editRedo.push(cloneSegs(app.draftSegments))
  app.draftSegments = app.editHistory.pop()
}

app.redoEdit = () => {
  if (!app.editMode || !app.editRedo.length) return
  app.editHistory.push(cloneSegs(app.draftSegments))
  app.draftSegments = app.editRedo.pop()
}

// 手动 K 帧：把播放头当前时间设为所属段（或当前选中段）的关键帧。
// 配合 , / . 逐帧步进，可以精确挑出想要的那一帧。
app.setKeyframeHere = async () => {
  if (!app.video || app.processing) return
  const seg = app.previewSeg || app.currentSeg
  if (!seg) { app.setError('请先把播放头定位到某个片段内'); return }
  const t = Number(app.currentTime)
  if (t < seg.start - 0.001 || t > seg.end + 0.001) {
    app.setError('当前播放头不在所选片段范围内')
    return
  }
  app.setError('')
  try {
    const res = await api.setKeyframe(app.video.id, seg.index, t)
    // 直接更新本地视频对象里的这一段的 kf_time / keyframe，无需整片重载
    const target = (app.video.segments || []).find((s) => s.index === seg.index)
    if (target) {
      target.kf_time = res.segment.kf_time
      target.kf_source = res.segment.kf_source
      target.keyframe = res.segment.keyframe
    }
    if (app.draftSegments && app.editMode) {
      const d = app.draftSegments.find((s) => s.index === seg.index)
      if (d) { d.kf_time = res.segment.kf_time; d.kf_source = res.segment.kf_source }
    }
    app.setError(`已将 #${seg.index} 的关键帧设到 ${t.toFixed(3)}s`, 'ok')
  } catch (e) {
    app.setError(e.message)
  }
}

app.applySegEdits = async () => {
  if (!app.video || !app.editMode || !app.dirty || app.processing) return
  app.setError('')
  app.applying = true
  try {
    await api.applySegments(
      app.video.id,
      app.draftSegments.map((s) => ({ start: s.start, end: s.end }))
    )
    app.exitSegEdit(true)
    app.startJobsPolling()
  } catch (e) {
    app.applying = false
    app.setError(e.message)
  }
}

// 全局快捷键：编辑中的撤销/重做 + 播放控制；输入框内一律不拦截
let rateRestore = 1
// 空格按下时间：用于识别 keyup 引发的按钮 click 并拦下，见 onKeyup
let spaceDownAt = 0

function onKeydown(e) {
  const tag = (e.target && e.target.tagName ? e.target.tagName : '').toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return
  if (e.target && e.target.isContentEditable) return

  const key = (e.key || '').toLowerCase()
  const mod = e.ctrlKey || e.metaKey

  if (app.editMode && mod && (key === 'z' || key === 'y')) {
    e.preventDefault()
    if (key === 'y' || e.shiftKey) app.redoEdit()
    else app.undoEdit()
    return
  }
  if (!app.video || mod || e.altKey) return

  if (key === ' ') {
    e.preventDefault()
    // 按住空格的键盘重复不处理，避免连续触发暂停/播放来回切
    if (e.repeat) return
    spaceDownAt = performance.now()
    app.togglePlay()
  } else if (key === 'j') {
    e.preventDefault()
    app.nudge(-2)
  } else if (key === 'l') {
    e.preventDefault()
    if (app.playerEl) app.playerEl.play().catch(() => {})
  } else if (key === 'arrowright') {
    // 按住 → 临时 2 倍速播放（预览段存在时循环整段），松开恢复原速度
    e.preventDefault()
    if (!e.repeat && app.playerEl) {
      rateRestore = app.playerEl.playbackRate
      app.playerEl.playbackRate = 2
      if (app.playerEl.paused) app.playerEl.play().catch(() => {})
    }
  } else if (key === ',') {
    e.preventDefault()
    app.stepFrame(-1)
  } else if (key === '.') {
    e.preventDefault()
    app.stepFrame(1)
  } else if (key === 'k') {
    // K 设关键帧：本工具的核心动作，优先于 J/K/L 里的"暂停"（暂停用空格）
    e.preventDefault()
    app.setKeyframeHere()
  } else if (key === 'escape') {
    app.previewSegId = ''
  }
}

function onKeyup(e) {
  const key = (e.key || '').toLowerCase()
  if (key === 'arrowright' && app.playerEl) {
    app.playerEl.playbackRate = rateRestore
    return
  }
  // 焦点在按钮上时，空格的 keyup 会触发一次按钮 click（如片段卡片 click
  // 会重新播放该段），把刚按下的暂停立刻抵消，表现为"卡一下继续播"。
  // 空格的播放/暂停统一由 keydown 处理，这里拦掉 keyup 引发的 click。
  if (
    key === ' ' &&
    spaceDownAt &&
    performance.now() - spaceDownAt < 800 &&
    e.target &&
    (e.target.tagName || '').toLowerCase() === 'button'
  ) {
    e.preventDefault()
  }
}

// ---------------------------------------------------------------- 播放 / 片段
// 定位；目标落在预览段之外时自动取消片段循环
app.seek = (seconds, keepPaused = false) => {
  const el = app.playerEl
  if (!el) return
  const limit = Math.max(0, ((app.video && app.video.duration) || 0) - 0.05)
  const t = Math.min(Math.max(0, Number(seconds) || 0), limit)
  const seg = app.previewSeg
  if (app.previewSegId && (!seg || t < seg.start - 0.1 || t > seg.end + 0.1)) {
    app.previewSegId = ''
  }
  el.currentTime = t
  if (keepPaused) el.pause()
  else el.play().catch(() => {})
}

// 点击分段卡片：选中即循环播放该段
app.seekSegment = (seg) => {
  if (!seg) return
  app.previewSegId = seg.id
  app.seek(seg.start + 0.02)
}

// 连续播放：取消片段循环，从当前位置继续正常播放
app.playContinuous = () => {
  app.previewSegId = ''
  const el = app.playerEl
  if (el && el.paused) el.play().catch(() => {})
}

app.togglePlay = () => {
  const el = app.playerEl
  if (!el) return
  if (el.paused) el.play().catch(() => {})
  else el.pause()
}

// 按秒跳转，保持当前播放/暂停状态
app.nudge = (delta) => {
  const el = app.playerEl
  if (!el) return
  const limit = Math.max(0, (el.duration || 0) - 0.02)
  const t = Math.min(limit, Math.max(0, el.currentTime + delta))
  const seg = app.previewSeg
  if (app.previewSegId && (!seg || t < seg.start - 0.02 || t > seg.end + 0.02)) {
    app.previewSegId = ''
  }
  el.currentTime = t
}

// 逐帧步进：先暂停，避免播放推着画面走导致跳帧不准
app.stepFrame = (dir) => {
  const el = app.playerEl
  if (!el) return
  if (!el.paused) el.pause()
  const fps = Number(app.video && app.video.fps) || 25
  app.nudge(dir / fps)
}

app.onTimeUpdate = (t) => {
  app.currentTime = t
}

// 片段循环：用 rAF 精确检查段尾，timeupdate 约 250ms 的间隔误差太大
let loopRaf = null

function tickLoop() {
  loopRaf = null
  const el = app.playerEl
  const seg = app.previewSeg
  if (!app.playing || !el) return
  if (seg && el.currentTime >= seg.end - 0.03) {
    el.currentTime = Math.max(0, seg.start + 0.01)
  }
  loopRaf = requestAnimationFrame(tickLoop)
}

function stopLoopWatch() {
  if (loopRaf) {
    cancelAnimationFrame(loopRaf)
    loopRaf = null
  }
}

app.onPlay = () => {
  app.playing = true
  if (!loopRaf) loopRaf = requestAnimationFrame(tickLoop)
}

app.onPause = () => {
  app.playing = false
  stopLoopWatch()
}

// 波形：后端按素材缓存，首次提取需要一两秒；用序号避免快速切换素材时旧响应覆盖
let waveformSeq = 0
app.loadWaveform = async (id) => {
  const seq = ++waveformSeq
  app.waveform = null
  if (!id) return
  app.waveformLoading = true
  try {
    const data = await api.getWaveform(id)
    if (seq === waveformSeq) app.waveform = data
  } catch (e) {
    if (seq === waveformSeq) app.waveform = null
  } finally {
    if (seq === waveformSeq) app.waveformLoading = false
  }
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
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('keyup', onKeyup)
})

onBeforeUnmount(() => {
  app.stopJobsPolling()
  if (errorTimer) { clearTimeout(errorTimer); errorTimer = null }
  window.removeEventListener('dragenter', onDragEnter)
  window.removeEventListener('dragover', onDragOver)
  window.removeEventListener('dragleave', onDragLeave)
  window.removeEventListener('drop', onDrop)
  window.removeEventListener('paste', onPaste)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('keyup', onKeyup)
  stopLoopWatch()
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
