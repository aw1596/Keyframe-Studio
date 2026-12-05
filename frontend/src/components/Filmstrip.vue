<script setup>
import { computed, inject, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api, fmtDuration, fmtTime } from '../api'

const app = inject('app')

// 缩略图加载失败的素材，用深色占位替换
const failed = reactive({})

const STATUS_LABELS = {
  imported: '已导入',
  analyzing: '分析中',
  segmented: '已切分',
  exported: '已导出',
  done: '已完成', // 旧版本分析完成后写入的状态
  error: '失败'
}

const STATUS_CLASS = {
  imported: 'idle',
  analyzing: 'busy',
  segmented: 'done',
  exported: 'exported',
  done: 'done',
  error: 'error'
}

const statusText = (v) => STATUS_LABELS[v.status] || v.status || '已导入'
const statusClass = (v) => STATUS_CLASS[v.status] || 'idle'

// ---------------------------------------------------------------- 分镜页画面条
// 底部显示当前选中视频的连续采样帧（电影胶片式画面带），
// 已分镜时按段平铺，段间用白边分隔，点击片段循环播放。
const isShot = computed(() => app.tab === 'shot')

const strip = reactive({ loading: false, frames: [], duration: 0, error: '' })
let stripSeq = 0

async function loadStrip(id) {
  const seq = ++stripSeq
  strip.loading = !!id
  strip.frames = []
  strip.duration = 0
  strip.error = ''
  if (!id) return
  try {
    const res = await api.getStrip(id, 16)
    if (seq !== stripSeq) return
    strip.frames = res.frames || []
    strip.duration = res.duration || 0
  } catch (e) {
    if (seq === stripSeq) {
      strip.frames = []
      // 显示后端返回的真实失败原因，便于判断是源文件不可达还是其他问题
      strip.error = e?.message || '画面条生成失败'
    }
  } finally {
    if (seq === stripSeq) strip.loading = false
  }
}

// ---------------------------------------------------------------- 时间轴滚动与缩放
// 分镜页胶片条当时间轴用：滚轮左右滚动，Ctrl+滚轮以鼠标位置为锚点缩放。
// 未切分默认按可视宽 2 倍铺开，切分后每段至少 MIN_SEG_WIDTH，段不再压缩在同一屏。
const ZOOM_MIN = 0.4
const ZOOM_MAX = 6
const MIN_SEG_WIDTH = 140

const binEl = ref(null)
const bandScroll = ref(null)
const zoom = ref(1)
const viewW = ref(0)

const baseWidth = computed(() => {
  const vw = viewW.value || 800
  return Math.max(vw * 2, (app.segments.length || 0) * MIN_SEG_WIDTH)
})

const trackWidth = computed(() => Math.max(160, Math.round(baseWidth.value * zoom.value)))
const zoomPct = computed(() => Math.round(zoom.value * 100))

let resizeObserver = null

function measureView() {
  if (!binEl.value) return
  // bin 左右各有 16px 内边距，画面带可用宽度要扣掉
  viewW.value = Math.max(0, binEl.value.clientWidth - 32)
  // 窗口变小时把过高的面板压回可用范围
  const clamped = clampBinHeight(binHeight.value)
  if (clamped !== binHeight.value) binHeight.value = clamped
}

onMounted(() => {
  measureView()
  if (typeof ResizeObserver !== 'undefined' && binEl.value) {
    resizeObserver = new ResizeObserver(measureView)
    resizeObserver.observe(binEl.value)
  }
})

onBeforeUnmount(() => {
  if (resizeObserver) resizeObserver.disconnect()
  window.removeEventListener('pointermove', onResizeMove)
  document.body.style.userSelect = ''
})

function onWheel(e) {
  const el = bandScroll.value
  if (!el) return
  if (e.ctrlKey) {
    if (!strip.duration) return
    // 以鼠标下的时间点为锚点缩放，缩放后该时间点仍停在鼠标位置
    const rect = el.getBoundingClientRect()
    const mouseX = e.clientX - rect.left
    const oldWidth = trackWidth.value
    const ratio = oldWidth > 0 ? (el.scrollLeft + mouseX) / oldWidth : 0
    const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12
    const next = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom.value * factor))
    if (Math.abs(next - zoom.value) < 0.001) return
    zoom.value = next
    nextTick(() => {
      el.scrollLeft = ratio * trackWidth.value - mouseX
    })
    return
  }
  // 竖向滚轮转成横向滚动；触控板的横向手势直接使用 deltaX
  const unit = e.deltaMode === 1 ? 16 : 1
  const delta = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY
  el.scrollLeft += delta * unit
}

// ---------------------------------------------------------------- 面板高度拖拽
// 胶片条上边缘可上下拖拽调整高度；画面带跟随铺满，结果记入 localStorage。
const MIN_BIN_HEIGHT = 140
const DEFAULT_BIN_HEIGHT = 176
const BIN_HEIGHT_KEY = 'kf.binHeight'

function readBinHeight() {
  try {
    const v = Number(localStorage.getItem(BIN_HEIGHT_KEY))
    if (Number.isFinite(v) && v >= MIN_BIN_HEIGHT) return v
  } catch (e) { /* localStorage 不可用时用默认值 */ }
  return DEFAULT_BIN_HEIGHT
}

const binHeight = ref(readBinHeight())

function maxBinHeight() {
  // 给上方播放器留出至少 320px，避免面板拉得过高
  return Math.max(MIN_BIN_HEIGHT, window.innerHeight - 320)
}

function clampBinHeight(h) {
  return Math.min(maxBinHeight(), Math.max(MIN_BIN_HEIGHT, h))
}

// 画面带高度 = 面板高度 - 标题栏 34 - 底部留白 10 - 滚动条 8
const bandHeight = computed(() => Math.max(60, Math.round(binHeight.value - 52)))

let resizing = false
let resizeStartY = 0
let resizeStartH = 0

function onResizeStart(e) {
  if (e.button !== 0) return
  resizing = true
  resizeStartY = e.clientY
  resizeStartH = binHeight.value
  e.preventDefault()
  document.body.style.userSelect = 'none'
  window.addEventListener('pointermove', onResizeMove)
  window.addEventListener('pointerup', onResizeEnd, { once: true })
}

function onResizeMove(e) {
  if (!resizing) return
  binHeight.value = clampBinHeight(resizeStartH + (resizeStartY - e.clientY))
}

function onResizeEnd() {
  resizing = false
  document.body.style.userSelect = ''
  window.removeEventListener('pointermove', onResizeMove)
  try {
    localStorage.setItem(BIN_HEIGHT_KEY, String(Math.round(binHeight.value)))
  } catch (e) { /* 忽略存储失败 */ }
}

let lastVideoId = ''

watch(
  () => [app.tab, app.currentId],
  ([tab, id]) => {
    if (id !== lastVideoId) {
      // 切换素材时回到 100% 并滚回开头
      lastVideoId = id
      zoom.value = 1
      if (bandScroll.value) bandScroll.value.scrollLeft = 0
    }
    if (tab === 'shot' && id) loadStrip(id)
    else if (tab !== 'shot') stripSeq++
  },
  { immediate: true }
)

// 片段块：按时间比例平铺，点击哪段就循环播放哪段
const segBlocks = computed(() => {
  const dur = strip.duration
  if (!dur || !app.segments.length) return []
  return app.segments.map((s) => {
    const left = Math.max(0, Math.min(100, (s.start / dur) * 100))
    const right = Math.max(left, Math.min(100, (s.end / dur) * 100))
    return { id: s.id, index: s.index, seg: s, left, width: right - left }
  })
})

const cursorPct = computed(() => {
  if (!strip.duration) return 0
  return Math.min(100, Math.max(0, (app.currentTime / strip.duration) * 100))
})
</script>

<template>
  <footer class="bin" ref="binEl" :style="{ height: binHeight + 'px' }">
    <!-- 上边缘拖拽条：上下拖动调整胶片条高度 -->
    <div
      class="bin-resizer"
      title="拖拽调整胶片条高度"
      @pointerdown="onResizeStart"
    ></div>
    <!-- 分镜页：连续画面条（选中即显示，切分后叠加段边界） -->
    <template v-if="isShot">
      <div class="bin-head">
        <span class="title">分镜胶片 · {{ app.video ? app.video.name : '未选择素材' }}</span>
        <span v-if="app.video">
          {{
            app.segments.length
              ? `${app.segments.length} 段 · 点击片段循环播放`
              : `未分镜 · 共 ${fmtDuration(app.video.duration)} · 切分后显示分段边界`
          }}
        </span>
        <span v-if="app.video" class="zoom-hint">
          滚轮左右滑动 · Ctrl+滚轮缩放 {{ zoomPct }}%
        </span>
        <button
          v-if="app.video"
          class="band-play"
          :class="{ on: !app.previewSegId }"
          title="取消片段循环，连续播放整条时间轴"
          @click="app.playContinuous()"
        >连续播放</button>
      </div>
      <div class="bin-body">
        <div v-if="!app.video" class="bin-empty">先在右侧素材库选择视频</div>
        <div v-else-if="strip.loading" class="bin-empty">正在生成画面条…</div>
        <div v-else-if="strip.error" class="bin-empty" :title="strip.error">
          画面条生成失败：{{ strip.error }}
        </div>
        <div v-else-if="!strip.frames.length" class="bin-empty">画面条暂无可用帧</div>
        <div v-else ref="bandScroll" class="band-scroll" @wheel.prevent="onWheel">
          <div class="film-band" :style="{ width: trackWidth + 'px', height: bandHeight + 'px' }">
            <img
              v-for="(f, i) in strip.frames"
              :key="i"
              class="band-frame"
              :src="api.stripUrl(app.video.id, f.name)"
              :title="`定位到 ${fmtTime(f.t)}`"
              draggable="false"
              @click="app.seek(f.t)"
            />
            <!-- 播放位置指针 -->
            <div class="band-cursor" :style="{ left: cursorPct + '%' }"></div>
            <!-- 片段块：左右白边分隔，点击循环播放该段 -->
            <div
              v-for="b in segBlocks"
              :key="b.id"
              class="band-seg"
              :class="{ active: b.id === app.previewSegId }"
              :style="{ left: b.left + '%', width: b.width + '%' }"
              :title="`第 ${b.index} 段 · 点击循环播放`"
              @click.stop="app.seekSegment(b.seg)"
            ></div>
          </div>
        </div>
      </div>
    </template>

    <!-- 其他页：素材条（原有） -->
    <template v-else>
      <div class="bin-head">
        <span class="title">素材</span>
        <span>共 {{ app.videos.length }} 个 · 点击卡片切换当前素材</span>
      </div>
      <div class="bin-body">
        <div class="bin-strip">
          <div v-if="!app.videos.length" class="bin-empty">
            还没有素材，在右侧「素材」面板导入视频
          </div>
          <div
            v-for="v in app.videos"
            :key="v.id"
            class="clip"
            :class="{ current: v.id === app.currentId }"
            :title="v.name"
            @click="app.selectVideo(v.id)"
          >
            <div class="cover-box">
              <img
                v-if="!failed[v.id]"
                class="cover"
                :src="api.thumbUrl(v.id)"
                alt=""
                loading="lazy"
                @error="failed[v.id] = true"
              />
              <div v-else class="cover-ph"></div>
              <span class="clip-status" :class="statusClass(v)">{{ statusText(v) }}</span>
              <span class="dur mono">{{ fmtDuration(v.duration) }}</span>
            </div>
            <div class="meta">
              <div class="cname">{{ v.name }}</div>
              <div class="csub">{{ v.segment_count || 0 }} 段</div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </footer>
</template>

<style scoped>
.bin {
  position: relative;
}

/* 上边缘拖拽条：悬停显示把手，上下拖动调整面板高度 */
.bin-resizer {
  position: absolute;
  top: -4px;
  left: 0;
  right: 0;
  height: 9px;
  cursor: ns-resize;
  z-index: 30;
}

.bin-resizer::after {
  content: '';
  position: absolute;
  left: 50%;
  top: 3px;
  width: 56px;
  height: 3px;
  margin-left: -28px;
  border-radius: 2px;
  background: #333c4e;
  opacity: 0;
  transition: opacity 0.15s ease, background 0.15s ease;
}

.bin:hover .bin-resizer::after {
  opacity: 1;
}

.bin-resizer:hover::after {
  background: var(--accent);
  opacity: 1;
}

/* 分镜页：可横向滚动的时间轴画面带 */
.zoom-hint {
  margin-left: auto;
  color: var(--muted);
}

.band-scroll {
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 2px;
}

.band-scroll::-webkit-scrollbar {
  height: 6px;
}

.band-scroll::-webkit-scrollbar-track {
  background: transparent;
}

.band-scroll::-webkit-scrollbar-thumb {
  background: #2c3342;
  border-radius: 3px;
}

.band-scroll::-webkit-scrollbar-thumb:hover {
  background: #3a4458;
}

.film-band {
  position: relative;
  display: flex;
  height: 76px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--line);
  background: #05070a;
}

.band-frame {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  object-fit: cover;
  cursor: pointer;
  opacity: 0.92;
  transition: opacity 0.12s ease;
}

.band-frame + .band-frame {
  border-left: 1px solid rgba(10, 12, 18, 0.8);
}

.band-frame:hover {
  opacity: 1;
}

/* 播放位置指针 */
.band-cursor {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: #ff5a5a;
  box-shadow: 0 0 6px rgba(255, 90, 90, 0.8);
  pointer-events: none;
  z-index: 3;
}

/* 片段块：左右白边分隔，点击循环播放 */
.band-seg {
  position: absolute;
  top: 0;
  bottom: 0;
  box-sizing: border-box;
  border-left: 2px solid rgba(255, 255, 255, 0.7);
  border-right: 2px solid rgba(255, 255, 255, 0.7);
  cursor: pointer;
  z-index: 2;
}

.band-seg:hover {
  background: rgba(255, 255, 255, 0.1);
}

.band-seg.active {
  background: rgba(79, 140, 255, 0.16);
  border-color: #fff;
}

/* 连续播放按钮 */
.band-play {
  padding: 3px 10px;
  font-size: 11px;
  line-height: 16px;
  border-radius: 6px;
  background: var(--panel-3);
}

.band-play.on {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
  font-weight: 600;
}

/* 素材条卡片（其他页沿用） */
.clip {
  width: 156px;
  flex: 0 0 auto;
  border-radius: 9px;
  overflow: hidden;
  cursor: pointer;
  background: #191d26;
  border: 2px solid transparent;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.clip:hover {
  border-color: #3a4458;
}

.clip.current {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent), 0 8px 20px rgba(79, 140, 255, 0.16);
}

.cover-box {
  position: relative;
  height: 84px;
  background: #05070a;
  overflow: hidden;
}

.cover,
.cover-ph {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}

.cover-ph {
  background: linear-gradient(120deg, #151922, #1f2531 50%, #151922);
}

.clip-status {
  position: absolute;
  left: 6px;
  top: 6px;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10px;
  line-height: 15px;
  background: rgba(6, 8, 12, 0.72);
  color: #cfd6e4;
  backdrop-filter: blur(4px);
}

.clip-status.busy { color: var(--warn); }
.clip-status.done { color: #9fc4ff; }
.clip-status.exported { color: #9de8bd; }
.clip-status.error { color: #ffb4ad; }

.dur {
  position: absolute;
  right: 6px;
  bottom: 6px;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10px;
  background: rgba(6, 8, 12, 0.72);
  color: #cfd6e4;
}

.meta {
  padding: 5px 8px 6px;
}

.cname {
  font-size: 11px;
  color: #c9cfdb;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.csub {
  font-size: 10.5px;
  color: var(--sub);
  margin-top: 2px;
}
</style>
