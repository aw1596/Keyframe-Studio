<script setup>
import { inject } from 'vue'
import SegmentCard from '../SegmentCard.vue'
import { api } from '../../api'

const app = inject('app')

// 关键帧尚未生成时给空字符串，交给 SegmentCard 显示占位
const thumbOf = (seg) =>
  seg.keyframe && app.video ? api.keyframeUrl(app.video.id, seg.keyframe) : ''
</script>

<template>
  <div class="panel-body">
    <template v-if="app.video">
      <div class="group-title">场景预设</div>
      <div class="seg">
        <button
          v-for="p in app.presets"
          :key="p.id"
          :class="{ on: p.id === app.presetId }"
          :disabled="app.processing"
          :title="`基准阈值 ${p.threshold} · 采样 ${p.sample_fps}fps · 最短段 ${p.min_duration}s`"
          @click="app.presetId = p.id"
        >{{ p.label }}</button>
      </div>

      <div class="group-title">灵敏度</div>
      <div class="slider-row">
        <input
          v-model.number="app.sensitivity"
          type="range"
          min="1"
          max="5"
          step="1"
          :disabled="app.processing"
        />
        <b class="mono">{{ app.sensitivity }}</b>
      </div>
      <p class="hint">数值越大越敏感，切点更多、分段更细。</p>

      <button
        class="primary mt"
        style="width: 100%"
        :disabled="app.processing"
        @click="app.runAnalysis()"
      >
        {{ app.processing ? '切分中…' : (app.segments.length ? '重新切分' : '开始切分') }}
      </button>

      <template v-if="app.video.params">
        <div class="group-title">本次切分参数</div>
        <div class="param-box">
          <div class="param-row"><span>预设</span><b>{{ app.video.params.preset_label }}</b></div>
          <div class="param-row"><span>阈值</span><b class="mono">{{ app.video.params.threshold }}</b></div>
          <div class="param-row"><span>最短段</span><b class="mono">{{ app.video.params.min_duration }}s</b></div>
          <div class="param-row"><span>采样</span><b class="mono">{{ app.video.params.sample_fps }}fps</b></div>
        </div>
      </template>

      <div class="group-title seg-title">
        <span>分段结果 <span class="muted">共 {{ app.segments.length }} 段</span></span>
        <button
          v-if="app.video"
          class="mini-btn"
          :disabled="app.processing || !app.segments.length"
          @click="app.editMode ? app.exitSegEdit() : app.startSegEdit()"
        >{{ app.editMode ? '完成编辑' : '编辑切点' }}</button>
      </div>
      <div v-if="!app.segments.length" class="empty-line">
        还没有分段，点「开始切分」生成；导入后不会自动切分。
      </div>
      <div v-else class="seg-grid">
        <SegmentCard
          v-for="seg in app.segments"
          :key="seg.id"
          :seg="seg"
          :active="seg.id === app.activeId"
          :thumb="thumbOf(seg)"
          :editable="app.canEditSegments"
          @seek="app.seekSegment"
          @open-clip="app.openClip"
          @split="app.splitSegment"
          @merge="app.mergeSegment"
        />
      </div>
    </template>

    <div v-else class="empty-line">先在「素材」中选择一个素材，再进行分镜切分</div>
  </div>
</template>

<style scoped>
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
  min-width: 16px;
  text-align: right;
  font-size: 12px;
  color: var(--text);
}

.param-box {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 8px;
  background: var(--panel-2);
  border: 1px solid var(--line);
}

.param-row {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--sub);
}

.param-row b {
  color: var(--text);
  font-weight: 600;
}

.seg-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.seg-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.mini-btn {
  padding: 2px 8px;
  font-size: 11px;
  border-radius: 5px;
  border: 1px solid var(--line);
  background: var(--panel-2);
  color: var(--sub);
  cursor: pointer;
}

.mini-btn:hover:not(:disabled) {
  color: var(--text);
  border-color: var(--accent);
}

.mini-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>
