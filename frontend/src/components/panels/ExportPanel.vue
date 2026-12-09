<script setup>
import { computed, inject, nextTick, onUnmounted, reactive, watch } from 'vue'
import { api, fmtTime, fmtFree, fmtSize } from '../../api'

const app = inject('app')

const CONTENTS = [
  { value: 'all', label: '全部' },
  { value: 'keyframes', label: '仅关键帧' },
  { value: 'clips', label: '仅片段' }
]

const RESOLUTIONS = [
  { value: 'original', label: '原始' },
  { value: '1080p', label: '1080p' },
  { value: '720p', label: '720p' }
]

// 关键帧加载失败的片段用占位块，避免破图
const failed = reactive({})
const thumbOf = (seg) =>
  seg.keyframe && app.video
    ? api.keyframeUrl(app.video.id, seg.keyframe, seg.kf_time)
    : ''
const pad = (i) => String(i).padStart(3, '0')

// ---------------------------------------------------------------- 悬停实时预览
// 整个面板共用一个隐藏 video 专门做逐帧定位，绝不操作中间的主播放器：
// 鼠标在片段卡片上移动时把横坐标换算成时间，seek 后把该帧画到卡片 canvas。
const hover = reactive({ index: 0, x: 0 })
let hoverVideo = null
let hoverVideoId = ''
let canvasEl = null
let pendingTime = 0
let lastSeekAt = 0
let hoverSeg = null
let hoverWidth = 1
let trailingTimer = null
const SEEK_INTERVAL = 80 // 移动节流：避免快速滑动把解码队列打爆

function onHoverMeta() {
  // 元数据就绪前收到的 seek 目标先缓存，就绪后补上
  if (hoverVideo && pendingTime) hoverVideo.currentTime = pendingTime
}

function ensureHoverVideo() {
  if (hoverVideo) return hoverVideo
  const v = document.createElement('video')
  v.muted = true
  v.playsInline = true
  v.preload = 'auto'
  v.style.cssText =
    'position:fixed;left:-9999px;top:0;width:2px;height:2px;opacity:0;pointer-events:none'
  v.addEventListener('seeked', drawHoverFrame)
  v.addEventListener('loadedmetadata', onHoverMeta)
  document.body.appendChild(v)
  hoverVideo = v
  return v
}

// 素材切换后隐藏 video 也要跟着换源；等第一次悬停再创建，避免启动就预载大视频
function syncHoverVideo() {
  const v = ensureHoverVideo()
  const id = app.video ? app.video.id : ''
  if (hoverVideoId === id) return v
  hoverVideoId = id
  pendingTime = 0
  if (!id) {
    v.removeAttribute('src')
    v.load()
    return v
  }
  v.src = api.fileUrl(id)
  v.load()
  return v
}

function setCanvas(el) {
  canvasEl = el
}

// 把当前隐藏 video 的帧按 cover 模式居中裁剪画到卡片 canvas
function drawHoverFrame() {
  const v = hoverVideo
  const cv = canvasEl
  if (!v || !cv || !v.videoWidth || !v.videoHeight) return
  const rect = cv.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  const dpr = window.devicePixelRatio || 1
  const w = Math.max(1, Math.round(rect.width * dpr))
  const h = Math.max(1, Math.round(rect.height * dpr))
  if (cv.width !== w) cv.width = w
  if (cv.height !== h) cv.height = h
  const ctx = cv.getContext('2d')
  const scale = Math.max(w / v.videoWidth, h / v.videoHeight)
  const dw = v.videoWidth * scale
  const dh = v.videoHeight * scale
  ctx.drawImage(v, (w - dw) / 2, (h - dh) / 2, dw, dh)
}

function seekHover(seg, ratio) {
  const v = hoverVideo
  if (!v) return
  const start = Number(seg.start) || 0
  const end = Number(seg.end) || 0
  const t = start + Math.max(0, Math.min(1, ratio)) * Math.max(0, end - start)
  // 正好落在段尾时解出来的可能是下一段首帧，向内收一点
  const target = Math.min(Math.max(start, t), Math.max(start, end - 0.05))
  pendingTime = target
  if (v.readyState >= 1) v.currentTime = target
}

function onHoverEnter(e, seg) {
  syncHoverVideo()
  hover.index = seg.index
  hoverSeg = seg
  const rect = e.currentTarget.getBoundingClientRect()
  hoverWidth = Math.max(1, rect.width)
  hover.x = Math.max(0, Math.min(rect.width, e.clientX - rect.left))
  lastSeekAt = performance.now()
  nextTick(() => {
    // 先画一帧当前已解码的画面，避免 seek 完成前卡片是黑的
    drawHoverFrame()
    seekHover(seg, hover.x / hoverWidth)
  })
}

// 节流窗口内被跳过的最后一次移动，补一次 seek，保证画面与白线最终一致
function scheduleTrailingSeek() {
  if (trailingTimer) return
  trailingTimer = setTimeout(() => {
    trailingTimer = null
    if (!hoverSeg) return
    lastSeekAt = performance.now()
    seekHover(hoverSeg, hover.x / hoverWidth)
  }, SEEK_INTERVAL)
}

function onHoverMove(e, seg) {
  if (hover.index !== seg.index) return
  const rect = e.currentTarget.getBoundingClientRect()
  hoverWidth = Math.max(1, rect.width)
  hover.x = Math.max(0, Math.min(rect.width, e.clientX - rect.left))
  const now = performance.now()
  if (now - lastSeekAt < SEEK_INTERVAL) {
    scheduleTrailingSeek()
    return
  }
  lastSeekAt = now
  seekHover(seg, hover.x / hoverWidth)
}

function onHoverLeave() {
  hover.index = 0
  hoverSeg = null
  if (trailingTimer) {
    clearTimeout(trailingTimer)
    trailingTimer = null
  }
  canvasEl = null
}

// 画质说明：默认原画质（流复制）完全不掉画质；重编码时才使用 CRF 滑块
const crfText = computed(() => (app.exportCrf === 0 ? '无损' : `CRF ${app.exportCrf}`))

// 缩放分辨率必须重编码，自动切到重编码模式，避免用户以为还能原画质导出
watch(
  () => app.exportResolution,
  (value) => {
    if (value !== 'original') app.exportCopy = false
  }
)
const mergeHint = computed(() => {
  if (!String(app.mergeText || '').trim()) return '留空则按勾选逐段导出'
  if (!app.mergeCount) return '没有匹配到当前分段，请检查格式，如 1-3,5,7-9'
  return `将合并 ${app.mergeCount} 段为一个文件，按顺序拼接；留空则按勾选逐段导出`
})

// ---------------------------------------------------------------- 体积预估
// 参数变化时防抖请求后端估算，导出前就能看到目标磁盘是否放得下
const estimate = reactive({
  loading: false,
  checked: false,
  estimated: 0,
  free: 0,
  enough: true,
  message: ''
})
let estimateTimer = null
let estimateSeq = 0

const exportBlocked = computed(() => estimate.checked && !estimate.enough)

async function runEstimate() {
  if (!app.video || !app.segments.length) return
  const seq = ++estimateSeq
  estimate.loading = true
  try {
    const res = await api.estimateExport(app.video.id, {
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
    if (seq !== estimateSeq) return
    estimate.checked = true
    estimate.estimated = res.estimated || 0
    estimate.free = res.free || 0
    estimate.enough = res.enough !== false
    estimate.message = res.message || ''
  } catch (e) {
    // 估算失败不阻塞导出，导出时后端仍会做硬校验
    if (seq === estimateSeq) {
      estimate.checked = false
      estimate.message = ''
    }
  } finally {
    if (seq === estimateSeq) estimate.loading = false
  }
}

function scheduleEstimate() {
  if (estimateTimer) clearTimeout(estimateTimer)
  estimateTimer = setTimeout(runEstimate, 400)
}

watch(
  () => [
    app.currentId,
    app.exportContent,
    app.exportCopy,
    app.exportCrf,
    app.exportResolution,
    app.exportMode,
    String(app.customDir || ''),
    String(app.packageName || ''),
    String(app.mergeText || ''),
    app.selectedSegments.join(','),
    app.segments.length
  ],
  scheduleEstimate,
  { immediate: true }
)

onUnmounted(() => {
  if (estimateTimer) clearTimeout(estimateTimer)
  estimateSeq++
  if (trailingTimer) {
    clearTimeout(trailingTimer)
    trailingTimer = null
  }
  hoverSeg = null
  // 彻底释放隐藏的逐帧预览 video
  if (hoverVideo) {
    hoverVideo.removeEventListener('seeked', drawHoverFrame)
    hoverVideo.removeEventListener('loadedmetadata', onHoverMeta)
    hoverVideo.pause()
    hoverVideo.removeAttribute('src')
    hoverVideo.load()
    hoverVideo.remove()
    hoverVideo = null
    hoverVideoId = ''
  }
  canvasEl = null
  hover.index = 0
})

// 切换素材后重置悬停状态，下一次悬停时隐藏 video 自动换成新素材源
watch(
  () => app.currentId,
  () => {
    hover.index = 0
    hoverSeg = null
    if (trailingTimer) {
      clearTimeout(trailingTimer)
      trailingTimer = null
    }
    hoverVideoId = ''
    pendingTime = 0
    if (hoverVideo) {
      hoverVideo.removeAttribute('src')
      hoverVideo.load()
    }
  }
)
</script>

<template>
  <div class="panel-body">
    <div class="group-title">导出内容</div>
    <div class="seg">
      <button
        v-for="c in CONTENTS"
        :key="c.value"
        :class="{ on: app.exportContent === c.value }"
        @click="app.exportContent = c.value"
      >{{ c.label }}</button>
    </div>

    <div class="group-title">画质</div>
    <label class="radio-row">
      <input v-model="app.exportCopy" type="radio" :value="true" />
      <span>原画质（不重编码，推荐）</span>
    </label>
    <label class="radio-row">
      <input v-model="app.exportCopy" type="radio" :value="false" />
      <span>重编码（可压缩体积）</span>
    </label>
    <p class="hint">
      原画质直接复制视频流，导出的片段和合并结果都与原片画质完全一致，不掉画质；
      切点按关键帧对齐，片段边界可能有小幅偏差。
    </p>
    <div class="slider-row" :class="{ disabled: app.exportCopy }">
      <input
        v-model.number="app.exportCrf"
        type="range"
        min="0"
        max="28"
        step="1"
        :disabled="app.exportCopy"
      />
      <b class="mono">{{ crfText }}</b>
    </div>
    <p v-if="app.exportCopy" class="hint">
      原画质不重编码，CRF 不生效；切换到「重编码」或选择非原始分辨率后可调。
    </p>
    <p v-else class="hint">
      重编码会损失一定画质，数值越小越接近原片，0 为无损（体积最大）；
      所有片段与合并结果使用同一 CRF，画质统一。
    </p>

    <div class="group-title">分辨率</div>
    <div class="seg">
      <button
        v-for="r in RESOLUTIONS"
        :key="r.value"
        :class="{ on: app.exportResolution === r.value }"
        @click="app.exportResolution = r.value"
      >{{ r.label }}</button>
    </div>
    <p class="hint">原始不缩放，可原画质导出；1080p / 720p 需要重编码缩放。</p>

    <div class="group-title">导出包名</div>
    <input
      v-model="app.packageName"
      type="text"
      spellcheck="false"
      placeholder="默认为素材名，可自行命名"
    />
    <p class="hint">同一位置的同名包会自动追加序号（-2、-3…），不会覆盖旧导出。</p>

    <div class="group-title">输出位置</div>
    <label class="radio-row">
      <input v-model="app.exportMode" type="radio" value="outputs" />
      <span>项目 outputs 目录</span>
    </label>
    <label class="radio-row">
      <input v-model="app.exportMode" type="radio" value="custom" />
      <span>自定义目录</span>
    </label>
    <div v-if="app.exportMode === 'custom'" class="row mt">
      <input
        v-model="app.customDir"
        type="text"
        class="mono"
        spellcheck="false"
        placeholder="例如 D:\导出"
      />
      <button :disabled="app.pickingDir" @click="app.pickPaths('dir', 'custom')">
        {{ app.pickingDir ? '…' : '选择…' }}
      </button>
    </div>
    <p class="hint">{{ app.exportRootHint }}</p>

    <template v-if="app.exportContent !== 'keyframes'">
      <div class="group-title">
        片段选择
        <span class="muted">已选 {{ app.selectedSegments.length }} / {{ app.segments.length }}</span>
      </div>
      <div v-if="!app.segments.length" class="empty-line">
        当前素材还没有分段，请先在「分镜」中切分。
      </div>
      <template v-else>
        <!-- 每段用关键帧做预览，导出前就能确认这段是什么内容 -->
        <div class="seg-preview-grid">
          <div
            v-for="seg in app.segments"
            :key="seg.index"
            class="seg-preview"
            :class="{ on: app.selectedSegments.includes(seg.index) }"
            :title="`第 ${seg.index} 段 · ${fmtTime(seg.start)} → ${fmtTime(seg.end)}`"
            @click="app.toggleSegment(seg.index)"
            @dblclick="app.seekSegment(seg)"
          >
            <div
              class="sp-thumb"
              @mouseenter="onHoverEnter($event, seg)"
              @mousemove="onHoverMove($event, seg)"
              @mouseleave="onHoverLeave"
            >
              <img
                v-if="thumbOf(seg) && !failed[seg.index]"
                v-show="hover.index !== seg.index"
                :src="thumbOf(seg)"
                alt=""
                loading="lazy"
                draggable="false"
                @error="failed[seg.index] = true"
              />
              <div v-else v-show="hover.index !== seg.index" class="sp-empty">无预览</div>
              <!-- 悬停时用隐藏 video 逐帧渲染，白线跟随鼠标横向位置 -->
              <template v-if="hover.index === seg.index">
                <canvas :ref="setCanvas" class="sp-canvas"></canvas>
                <div class="sp-line" :style="{ left: hover.x + 'px' }"></div>
              </template>
              <span class="sp-check">✓</span>
              <span class="sp-num mono">#{{ pad(seg.index) }}</span>
            </div>
            <div class="sp-meta">
              <span class="mono">{{ fmtTime(seg.start) }}</span>
              <span class="mono">{{ seg.duration.toFixed(1) }}s</span>
            </div>
          </div>
        </div>
        <p class="hint">点击卡片勾选 / 取消，双击定位到原片对应位置。</p>
        <div class="row mt">
          <button @click="app.selectAllSegments()">全选</button>
          <button :disabled="!app.selectedSegments.length" @click="app.clearSegments()">清空</button>
        </div>

        <div class="group-title">合并输出</div>
        <input
          v-model="app.mergeText"
          type="text"
          class="mono"
          spellcheck="false"
          placeholder="1-3,5,7-9"
        />
        <p class="hint">{{ mergeHint }}</p>
      </template>
    </template>

    <!-- 导出前连通性检查：预计体积 vs 目标磁盘剩余 -->
    <div
      v-if="app.video && app.segments.length"
      class="space-box"
      :class="{ bad: exportBlocked }"
    >
      <div class="space-line">
        <span>预计体积</span>
        <b class="mono">{{ estimate.checked ? fmtSize(estimate.estimated) : '—' }}</b>
      </div>
      <div class="space-line">
        <span>目标磁盘剩余</span>
        <b class="mono">{{ estimate.free ? fmtFree(estimate.free) : '—' }}</b>
      </div>
      <p v-if="estimate.loading" class="space-msg">正在估算…</p>
      <p v-else-if="estimate.checked && !estimate.enough" class="space-msg">{{ estimate.message }}</p>
      <p v-else-if="estimate.checked" class="space-msg ok">空间充足，可以导出</p>
    </div>

    <button
      class="primary mt"
      style="width: 100%"
      :disabled="app.processing || !app.video || !app.segments.length || exportBlocked"
      @click="app.runExport()"
    >
      {{ app.processing ? '处理中…' : exportBlocked ? '磁盘空间不足' : '开始导出' }}
    </button>

    <template v-if="app.video && app.video.export_dir">
      <div class="group-title">最近导出目录</div>
      <code class="out-path" :title="app.video.export_dir">{{ app.video.export_dir }}</code>
      <button class="mt" style="width: 100%" @click="app.openFolder()">打开文件夹</button>
    </template>
  </div>
</template>

<style scoped>
.radio-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text);
  padding: 3px 0;
  cursor: pointer;
}

.radio-row input[type="radio"] {
  accent-color: var(--accent);
  cursor: pointer;
}

.slider-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.slider-row input[type="range"] {
  flex: 1;
  accent-color: var(--accent);
  cursor: pointer;
}

.slider-row b {
  min-width: 20px;
  text-align: right;
  font-size: 12px;
  color: var(--text);
}

/* 原画质模式下 CRF 滑块常显但不可调，避免用户找不到 */
.slider-row.disabled input[type="range"] {
  opacity: 0.4;
  cursor: not-allowed;
}

.slider-row.disabled b {
  color: var(--sub);
}

/* 片段预览卡片：与素材卡片同一风格，缩略图 + 段号 + 时间码 */
.seg-preview-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.seg-preview {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #151922;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.seg-preview:hover {
  border-color: #3a4458;
}

.seg-preview.on {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent);
}

.sp-thumb {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #05070a;
  overflow: hidden;
}

.sp-thumb img {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}

/* 悬停逐帧预览层与跟随白线 */
.sp-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
}

.sp-line {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: #fff;
  pointer-events: none;
  box-shadow: 0 0 4px rgba(255, 255, 255, 0.55);
}

.sp-empty {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  font-size: 11px;
  color: var(--sub);
  background: linear-gradient(120deg, #151922, #1f2531 50%, #151922);
}

.sp-check {
  position: absolute;
  top: 5px;
  right: 5px;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  color: transparent;
  background: rgba(6, 8, 12, 0.6);
  border: 1px solid rgba(255, 255, 255, 0.4);
  transition: 0.15s;
}

.seg-preview.on .sp-check {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}

.sp-num {
  position: absolute;
  left: 5px;
  bottom: 5px;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10px;
  color: #dde3ee;
  background: rgba(6, 8, 12, 0.72);
  backdrop-filter: blur(4px);
}

.sp-meta {
  display: flex;
  justify-content: space-between;
  gap: 6px;
  padding: 5px 7px 6px;
  font-size: 10px;
  color: var(--sub);
}

.out-path {
  display: block;
  padding: 6px 8px;
  border-radius: 7px;
  background: var(--panel-2);
  border: 1px solid var(--line);
  font-family: "Cascadia Mono", Consolas, monospace;
  font-size: 11px;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 体积 / 剩余空间预览 */
.space-box {
  margin-top: 12px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--panel-2);
}

.space-box.bad {
  border-color: #7a2f2f;
  background: rgba(122, 47, 47, 0.12);
}

.space-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 2px 0;
  font-size: 11.5px;
  color: var(--sub);
}

.space-line b {
  color: var(--text);
  font-weight: 600;
}

.space-msg {
  margin: 6px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--sub);
}

.space-msg.ok {
  color: #5fa87a;
}

.space-box.bad .space-msg {
  color: #e08585;
}
</style>
