<script setup>
import { inject, reactive, ref } from 'vue'
import SegmentCard from '../SegmentCard.vue'
import { api, fmtDuration } from '../../api'

const app = inject('app')

// 缩略图加载失败的素材用深色占位
const failed = reactive({})
const expanded = ref(true) // 素材列表折叠开关

// 关键帧尚未生成时给空字符串，交给 SegmentCard 显示占位
const thumbOf = (seg) =>
  seg.keyframe && app.video
    ? api.keyframeUrl(app.video.id, seg.keyframe, seg.kf_time)
    : ''
</script>

<template>
  <div class="panel-body shot-panel">
    <!-- 编辑切点时：右侧显示分段卡片（拆分/合并操作） -->
    <template v-if="app.editMode">
      <div class="group-title seg-title">
        <span>分段结果 <span class="muted">共 {{ app.segments.length }} 段</span></span>
        <button
          class="mini-btn"
          :disabled="app.processing || !app.segments.length"
          @click="app.exitSegEdit()"
        >完成编辑</button>
      </div>
      <div class="seg-grid edit-grid">
        <SegmentCard
          v-for="seg in app.segments"
          :key="seg.id"
          :seg="seg"
          :active="seg.id === app.activeId"
          :thumb="thumbOf(seg)"
          :editable="true"
          @seek="app.seekSegment"
          @open-clip="app.openClip"
          @split="app.splitSegment"
          @merge="app.mergeSegment"
        />
      </div>
    </template>

    <!-- 常态：切分控制 + 素材库（布局与素材页一致） -->
    <template v-else>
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

      <div class="slider-row">
        <span class="lab">灵敏度</span>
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
        :disabled="app.processing || !app.video"
        @click="app.runAnalysis()"
      >
        {{ app.processing ? '切分中…' : (app.segments.length ? '重新切分' : '开始切分') }}
      </button>

      <template v-if="app.video && app.video.params">
        <div class="group-title">本次切分参数</div>
        <div class="param-box">
          <div class="param-row"><span>预设</span><b>{{ app.video.params.preset_label }}</b></div>
          <div class="param-row"><span>阈值</span><b class="mono">{{ app.video.params.threshold }}</b></div>
          <div class="param-row"><span>最短段</span><b class="mono">{{ app.video.params.min_duration }}s</b></div>
          <div class="param-row"><span>采样</span><b class="mono">{{ app.video.params.sample_fps }}fps</b></div>
        </div>
      </template>

      <div class="group-title lib-title">
        <span>素材库 <span class="muted">共 {{ app.videos.length }}</span></span>
        <button class="mini-btn" @click="expanded = !expanded">
          {{ expanded ? '收起' : '展开' }}
        </button>
      </div>
      <div v-if="expanded" class="media-grid lib-grid">
        <div v-if="!app.videos.length" class="empty-line">暂无素材，先在「素材」页导入视频</div>
        <div
          v-for="v in app.videos"
          :key="v.id"
          class="media-card"
          :class="{ cur: v.id === app.currentId }"
          :title="v.name"
          @click="app.selectVideo(v.id)"
        >
          <div class="media-cover">
            <img
              v-if="!failed[v.id]"
              :src="api.thumbUrl(v.id)"
              alt=""
              loading="lazy"
              draggable="false"
              @error="failed[v.id] = true"
            />
            <div v-else class="cover-ph"></div>
            <span class="del" title="移除素材" @click.stop="app.removeVideo(v)">×</span>
          </div>
          <div class="media-meta">
            <div class="media-name">{{ v.name }}</div>
            <div class="media-sub">{{ fmtDuration(v.duration) }} · {{ v.segment_count || 0 }} 段</div>
          </div>
        </div>
      </div>

      <div v-if="!app.video" class="empty-line mt">选择上方素材后，点「开始切分」；分段结果看下方胶片条</div>
    </template>
  </div>
</template>

<style scoped>
.shot-panel {
  /* 与素材页一致：占满面板高度，整体滚动（继承 .panel-body 的 overflow-y: auto） */
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.lab {
  flex: 0 0 auto;
  font-size: 12px;
  color: var(--sub);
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
  font-size: 12px;
  color: var(--sub);
}

.param-row b {
  color: var(--text);
  font-weight: 600;
}

.lib-title {
  margin-top: 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.lib-grid {
  /* 纯 grid 列表，滚动交给外层 .panel-body；不再叠加 flex/overflow 导致行高塌陷 */
}

/* 右上角删除按钮：悬停卡片时出现，与素材页一致 */
.del {
  position: absolute;
  right: 5px;
  top: 5px;
  width: 18px;
  height: 18px;
  line-height: 16px;
  text-align: center;
  border-radius: 50%;
  font-size: 14px;
  color: #cfd6e4;
  background: rgba(6, 8, 12, 0.72);
  opacity: 0;
  transition: opacity 0.15s ease, background 0.15s ease;
}

.media-card:hover .del {
  opacity: 1;
}

.del:hover {
  background: var(--drop);
  color: #fff;
}

.media-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-auto-rows: auto;
  gap: 8px;
}

.media-card {
  position: relative;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #151922;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.media-card:hover {
  border-color: #3a4458;
}

.media-card.cur {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent);
}

.media-cover {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #05070a;
  overflow: hidden;
}

.media-cover img,
.cover-ph {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}

.cover-ph {
  background: linear-gradient(120deg, #151922, #1f2531 50%, #151922);
}

.media-meta {
  padding: 5px 7px 6px;
}

.media-name {
  font-size: 11px;
  color: #c9cfdb;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.media-sub {
  font-size: 10.5px;
  color: var(--sub);
  margin-top: 2px;
}

.seg-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.edit-grid {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
</style>
