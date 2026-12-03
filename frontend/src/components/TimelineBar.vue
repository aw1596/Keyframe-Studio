<script setup>
import { computed, ref } from 'vue'
import { fmtTime } from '../api'

const props = defineProps({
  segments: { type: Array, default: () => [] },
  duration: { type: Number, default: 0 },
  currentTime: { type: Number, default: 0 },
  activeId: { type: String, default: '' }
})
// 第二参数 keepPaused=true 表示"定位后暂停"，用于点关键帧刻度时停在那一帧
const emit = defineEmits(['seek'])

const barEl = ref(null)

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

function onClick(e) {
  if (!props.duration || !barEl.value) return
  const rect = barEl.value.getBoundingClientRect()
  const pct = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width))
  emit('seek', pct * props.duration, false)
}

function onMarker(seg, e) {
  e.stopPropagation()
  emit('seek', keyframeTime(seg), true)
}
</script>

<template>
  <div class="timeline-wrap">
    <div ref="barEl" class="timeline" @click="onClick">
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

      <div class="tl-cursor" :style="{ left: cursorPct + '%' }"></div>
    </div>
    <div class="legend">
      <span><i class="dot kf"></i>关键帧位置</span>
      <span>点击时间轴定位原片</span>
      <span class="time mono">{{ fmtTime(currentTime) }} / {{ fmtTime(duration) }}</span>
    </div>
  </div>
</template>

<style scoped>
.timeline-wrap {
  margin-top: 12px;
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
  gap: 14px;
  margin-top: 7px;
  font-size: 12px;
  color: var(--muted);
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
</style>
