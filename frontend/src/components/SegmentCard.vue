<script setup>
import { computed } from 'vue'
import { fmtTime } from '../api'

const props = defineProps({
  seg: { type: Object, required: true },
  active: { type: Boolean, default: false },
  thumb: { type: String, default: '' },
  editable: { type: Boolean, default: false }
})
const emit = defineEmits(['seek', 'open-clip', 'split', 'merge'])
</script>

<template>
  <article class="seg-card" :class="{ active }" @click="emit('seek', seg)">
    <div class="seg-thumb">
      <img v-if="thumb" :src="thumb" :alt="`第 ${seg.index} 段关键帧`" loading="lazy" />
      <div v-else class="thumb-empty">{{ editable ? '应用后生成' : '关键帧生成中…' }}</div>
      <span class="badge mono">#{{ String(seg.index).padStart(3, '0') }}</span>
      <span class="dur mono">{{ seg.duration.toFixed(1) }}s</span>
      <button
        v-if="seg.clip"
        class="clip-btn"
        title="在新标签页打开切好的片段"
        @click.stop="emit('open-clip', seg)"
      >▶ 片段</button>
    </div>
    <div class="seg-body">
      <div class="tc mono">{{ fmtTime(seg.start) }}</div>
      <div class="tc-sub mono">→ {{ fmtTime(seg.end) }}</div>
    </div>
    <div v-if="editable" class="seg-edit">
      <button title="在段中点拆分" @click.stop="emit('split', seg)">拆分</button>
      <button title="与相邻段合并" @click.stop="emit('merge', seg)">合并</button>
    </div>
  </article>
</template>

<style scoped>
.seg-card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  transition: border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
}

.seg-card:hover {
  border-color: #3a4458;
  transform: translateY(-1px);
}

.seg-card.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent), 0 8px 24px rgba(79, 140, 255, 0.12);
}

.seg-thumb {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #05070a;
  overflow: hidden;
}

.seg-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.thumb-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--muted);
  font-size: 12px;
}

.badge,
.dur {
  position: absolute;
  top: 8px;
  padding: 2px 6px;
  border-radius: 6px;
  font-size: 11px;
  background: rgba(6, 8, 12, 0.72);
  backdrop-filter: blur(4px);
  color: #d7deec;
}

.badge { left: 8px; }
.dur { right: 8px; }

.clip-btn {
  position: absolute;
  right: 8px;
  bottom: 8px;
  padding: 3px 9px;
  font-size: 11px;
  border-radius: 999px;
  background: rgba(6, 8, 12, 0.78);
  border: 1px solid rgba(255, 255, 255, 0.18);
  color: #dfe6f3;
  backdrop-filter: blur(4px);
  opacity: 0;
  transition: opacity 0.15s ease;
}

.seg-card:hover .clip-btn {
  opacity: 1;
}

.clip-btn:hover {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}

/* 右侧面板 2 列时卡片较窄，时间码改为竖排，避免左右挤压溢出 */
.seg-body {
  padding: 7px 8px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
}

.tc {
  font-size: 11.5px;
  color: var(--text);
}

.tc-sub {
  font-size: 10.5px;
  color: var(--muted);
}

/* 切点编辑：拆分 / 合并 */
.seg-edit {
  display: flex;
  gap: 4px;
  padding: 0 8px 7px;
}

.seg-edit button {
  flex: 1;
  padding: 2px 0;
  font-size: 10.5px;
  border-radius: 5px;
  border: 1px solid var(--line);
  background: var(--panel-2);
  color: var(--sub);
  cursor: pointer;
}

.seg-edit button:hover {
  color: var(--text);
  border-color: var(--accent);
}
</style>
