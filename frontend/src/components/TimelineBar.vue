<script setup>
import { computed, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { fmtTime } from '../api'

const props = defineProps({
  segments: { type: Array, default: () => [] },
  duration: { type: Number, default: 0 },
  currentTime: { type: Number, default: 0 },
  activeId: { type: String, default: '' },
  editable: { type: Boolean, default: false },
  minDuration: { type: Number, default: 0.2 },
  waveform: { type: Object, default: null }
})
// seek 第二参数 keepPaused=true 表示"定位后暂停"；其余事件服务于切点编辑
const emit = defineEmits(['seek', 'split', 'remove-boundary', 'update-boundary', 'boundary-drag-start'])

const barEl = ref(null)
const scrollEl = ref(null)
const innerEl = ref(null)
const waveEl = ref(null)
const zoom = ref(1)
const dragging = ref(null) // { index, time }
const dragTip = ref(null)  // { pct, time }
let waveObserver = null

const cursorPct = computed(() => {
  if (!props.duration) return 0
  return Math.min(100, Math.max(0, (props.currentTime / props.duration) * 100))
})

// 关键帧取每段中点，与后端提取缩略图的时间点保持一致
function keyframeTime(seg) {
  return seg.start + seg.duration / 2
}

function markerPct(seg) {
  if (!props.duration) return 0
  return Math.min(100, Math.max(0, (keyframeTime(seg) / props.duration) * 100))
}

function pctFromEvent(e) {
  if (!barEl.value || !props.duration) return 0
  const rect = barEl.value.getBoundingClientRect()
  return Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width))
}

function onClick(e) {
  if (!props.duration || !barEl.value) return
  emit('seek', pctFromEvent(e) * props.duration, false)
}

function onMarker(seg, e) {
  e.stopPropagation()
  emit('seek', keyframeTime(seg), true)
}

// 内部切点 = 第 i 段的结尾；拖动范围由两侧段各保留 minDuration 决定
function boundaryRange(i) {
  const a = props.segments[i]
  const b = props.segments[i + 1]
  if (!a || !b) return null
  return { lo: a.start + props.minDuration, hi: b.end - props.minDuration }
}

function startDrag(i, e) {
  if (!props.editable) return
  const range = boundaryRange(i)
  if (!range || range.hi <= range.lo) return
  e.preventDefault()
  e.stopPropagation()
  dragging.value = { index: i, time: null }
  emit('boundary-drag-start', i)
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', endDrag)
  window.addEventListener('pointercancel', endDrag)
}

function onDragMove(e) {
  if (!dragging.value) return
  const range = boundaryRange(dragging.value.index)
  if (!range) return
  const raw = pctFromEvent(e) * props.duration
  const t = Math.min(range.hi, Math.max(range.lo, raw))
  dragging.value.time = t
  dragTip.value = { pct: props.duration ? (t / props.duration) * 100 : 0, time: t }
  emit('update-boundary', dragging.value.index, t)
}

// 松手后定位到切点并暂停，方便确认这一刀切在哪
function endDrag() {
  if (!dragging.value) return
  const t = dragging.value.time
  dragging.value = null
  dragTip.value = null
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', endDrag)
  window.removeEventListener('pointercancel', endDrag)
  if (t != null) emit('seek', t, true)
}

function onDblClick(e) {
  if (!props.editable || !props.duration) return
  const t = pctFromEvent(e) * props.duration
  // 双击会先触发两次单击 seek，这里停在切点位置，避免视频继续播放干扰编辑
  emit('seek', t, true)
  emit('split', t)
}

// 双击或右键切点：删除该切点，两侧段合并
function onRemove(i, e) {
  if (!props.editable) return
  if (e) {
    e.preventDefault()
    e.stopPropagation()
  }
  emit('remove-boundary', i)
}

// Ctrl+滚轮缩放，以鼠标所在时间点为锚点，缩放后视觉位置不跳
function onWheelZoom(e) {
  const scroll = scrollEl.value
  if (!scroll) return
  const old = zoom.value
  const factor = e.deltaY < 0 ? 1.2 : 1 / 1.2
  const next = Math.min(10, Math.max(1, Math.round(old * factor * 10) / 10))
  if (next === old) return
  const rect = scroll.getBoundingClientRect()
  const anchorX = e.clientX - rect.left + scroll.scrollLeft
  const ratio = scroll.scrollWidth ? anchorX / scroll.scrollWidth : 0
  zoom.value = next
  nextTick(() => {
    const maxScroll = Math.max(0, scroll.scrollWidth - scroll.clientWidth)
    scroll.scrollLeft = Math.min(
      maxScroll,
      Math.max(0, ratio * scroll.scrollWidth - (e.clientX - rect.left))
    )
  })
}

// 波形按内层实际像素宽度绘制，缩放或容器尺寸变化时重绘
function drawWave() {
  const canvas = waveEl.value
  const inner = innerEl.value
  if (!canvas || !inner) return
  const w = Math.max(1, inner.clientWidth)
  const h = 30
  const dpr = window.devicePixelRatio || 1
  canvas.width = Math.round(w * dpr)
  canvas.height = Math.round(h * dpr)
  canvas.style.width = w + 'px'
  canvas.style.height = h + 'px'
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  const mid = h / 2
  const peaks = props.waveform && props.waveform.peaks
  if (!peaks || !peaks.length) {
    // 无音轨 / 尚在提取：画一条淡中线占位
    ctx.fillStyle = 'rgba(255, 255, 255, 0.12)'
    ctx.fillRect(0, mid - 0.5, w, 1)
    return
  }
  ctx.fillStyle = 'rgba(110, 150, 240, 0.45)'
  const n = peaks.length
  const step = w > 2400 ? 2 : 1
  for (let x = 0; x < w; x += step) {
    const idx = Math.min(n - 1, Math.floor((x / w) * n))
    const bar = Math.max(1, peaks[idx] * (h - 2))
    ctx.fillRect(x, mid - bar / 2, step, bar)
  }
}

watch([() => props.waveform, zoom], () => nextTick(drawWave))

onMounted(() => {
  drawWave()
  if (innerEl.value && window.ResizeObserver) {
    waveObserver = new ResizeObserver(() => drawWave())
    waveObserver.observe(innerEl.value)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', endDrag)
  window.removeEventListener('pointercancel', endDrag)
  if (waveObserver) {
    waveObserver.disconnect()
    waveObserver = null
  }
})
</script>

<template>
  <div class="timeline-wrap">
    <div ref="scrollEl" class="tl-scroll" @wheel.ctrl.prevent="onWheelZoom">
      <div ref="innerEl" class="tl-inner" :style="{ width: (zoom * 100) + '%' }">
        <canvas ref="waveEl" class="waveform"></canvas>
        <div ref="barEl" class="timeline" :class="{ editing: editable }" @click="onClick" @dblclick="onDblClick">
      <div
        v-for="seg in segments"
        :key="seg.id"
        class="tl-seg"
        :class="{ active: seg.id === activeId }"
        :style="{ flexGrow: Math.max(seg.duration, 0.05) }"
        :title="`#${seg.index}  ${fmtTime(seg.start)} → ${fmtTime(seg.end)}`"
      >
        <span class="tl-num mono">{{ seg.index }}</span>
      </div>

      <!-- 关键帧位置刻度：每条对应一段的代表帧（段中点） -->
      <div class="kf-layer">
        <i
          v-for="seg in segments"
          :key="'kf-' + seg.id"
          class="kf-mark"
          :class="{ active: seg.id === activeId }"
          :style="{ left: markerPct(seg) + '%' }"
          :title="`关键帧 #${seg.index} · ${fmtTime(keyframeTime(seg))}（点击定位并暂停）`"
          @click="onMarker(seg, $event)"
        ></i>
      </div>

      <!-- 编辑态：可拖动的切点手柄（双击 / 右键删除并合并两侧段） -->
      <div v-if="editable && segments.length > 1" class="cut-layer">
        <div
          v-for="(seg, i) in segments.slice(0, -1)"
          :key="'cut-' + seg.id"
          class="cut-handle"
          :class="{ dragging: dragging && dragging.index === i }"
          :style="{ left: (duration ? (seg.end / duration) * 100 : 0) + '%' }"
          title="拖动调整切点 · 双击或右键删除并合并"
          @pointerdown="startDrag(i, $event)"
          @dblclick="onRemove(i, $event)"
          @contextmenu="onRemove(i, $event)"
          @click.stop
        ><span class="cut-grip"></span></div>
      </div>

      <div v-if="dragTip" class="cut-tip mono" :style="{ left: dragTip.pct + '%' }">{{ fmtTime(dragTip.time) }}</div>

      <div class="tl-cursor" :style="{ left: cursorPct + '%' }"></div>
        </div>
      </div>
    </div>
    <div class="legend">
      <span><i class="dot kf"></i>关键帧位置</span>
      <span>点击时间轴定位原片</span>
      <span class="zoom mono">×{{ zoom.toFixed(1) }}</span>
      <span class="hint">Ctrl+滚轮缩放</span>
      <span class="time mono">{{ fmtTime(currentTime) }} / {{ fmtTime(duration) }}</span>
    </div>
  </div>
</template>

<style scoped>
.timeline-wrap {
  margin-top: 12px;
}

/* 缩放容器：放大后横向滚动，波形与段条共享同一坐标系 */
.tl-scroll {
  overflow-x: auto;
  overflow-y: hidden;
  padding-top: 2px;
}

.tl-scroll::-webkit-scrollbar {
  height: 8px;
}

.tl-scroll::-webkit-scrollbar-thumb {
  background: #2b3447;
  border-radius: 4px;
}

.tl-inner {
  min-width: 100%;
}

.waveform {
  display: block;
  width: 100%;
  height: 30px;
  margin-bottom: 4px;
  border-radius: 6px;
  background: rgba(13, 16, 22, 0.6);
}

.timeline {
  position: relative;
  display: flex;
  gap: 2px;
  height: 28px;
  cursor: pointer;
  border-radius: 8px;
  overflow: visible;
  background: #0d1016;
  border: 1px solid var(--line);
}

.tl-seg {
  position: relative;
  flex-basis: 0;
  min-width: 4px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #2b3447;
  transition: background 0.15s ease;
}

.tl-seg:first-child {
  border-radius: 7px 0 0 7px;
}

.tl-seg:last-child {
  border-radius: 0 7px 7px 0;
}

.tl-seg:hover {
  background: #3a4661;
}

.tl-seg.active {
  background: var(--accent);
}

.tl-num {
  font-size: 10px;
  color: rgba(255, 255, 255, 0.72);
  pointer-events: none;
  user-select: none;
}

.kf-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.kf-mark {
  position: absolute;
  bottom: 0;
  width: 2px;
  height: 9px;
  margin-left: -1px;
  border-radius: 1px;
  background: rgba(255, 255, 255, 0.9);
  box-shadow: 0 0 3px rgba(0, 0, 0, 0.6);
  cursor: pointer;
  pointer-events: auto;
  transition: height 0.12s ease, background 0.12s ease;
}

.kf-mark.active {
  background: #cfe0ff;
}

.kf-mark:hover {
  height: 15px;
  background: #fff;
  box-shadow: 0 0 7px rgba(255, 255, 255, 0.85);
}

.tl-cursor {
  position: absolute;
  top: -2px;
  bottom: -2px;
  width: 2px;
  background: #fff;
  box-shadow: 0 0 8px rgba(255, 255, 255, 0.65);
  pointer-events: none;
}

.legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-top: 7px;
  font-size: 12px;
  color: var(--muted);
}

.legend .zoom {
  color: var(--accent);
}

.legend .hint {
  opacity: 0.75;
}

.legend .dot {
  display: inline-block;
  width: 2px;
  height: 9px;
  border-radius: 1px;
  background: rgba(255, 255, 255, 0.9);
  margin-right: 5px;
  vertical-align: -1px;
}

.legend .time {
  margin-left: auto;
  color: var(--text);
  font-size: 12px;
}

/* 切点编辑 */
.timeline.editing {
  cursor: crosshair;
}

.cut-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 2;
}

.cut-handle {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 14px;
  margin-left: -7px;
  display: grid;
  place-items: center;
  pointer-events: auto;
  cursor: col-resize;
  z-index: 3;
}

.cut-grip {
  width: 3px;
  height: 100%;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.5);
  transition: background 0.12s ease, box-shadow 0.12s ease;
}

.cut-handle:hover .cut-grip,
.cut-handle.dragging .cut-grip {
  background: #ffd166;
  box-shadow: 0 0 7px rgba(255, 209, 102, 0.85);
}

.cut-tip {
  position: absolute;
  top: 50%;
  transform: translate(-50%, -50%);
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10.5px;
  color: #10131a;
  background: #ffd166;
  pointer-events: none;
  z-index: 4;
  white-space: nowrap;
}
</style>
