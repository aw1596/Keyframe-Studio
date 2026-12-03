<script setup>
import { inject } from 'vue'
import TimelineBar from './TimelineBar.vue'
import { api, fmtDuration, fmtTime } from '../api'

const app = inject('app')

const shortName = (index) => `#${String(index).padStart(3, '0')}`
</script>

<template>
  <section class="stage">
    <div class="player">
      <video
        v-if="app.video"
        :ref="(el) => (app.playerEl = el)"
        :src="app.fileUrl"
        controls
        preload="metadata"
        @timeupdate="app.currentTime = $event.target.currentTime"
      ></video>
      <div v-else class="player-empty">
        <b>{{ app.videos.length ? '选择一个素材开始分镜' : '导入视频后开始自动分镜' }}</b>
        在右侧「素材」中导入视频，素材会出现在底部素材条
      </div>

      <div v-if="app.video" class="player-tag">
        <span class="name">{{ app.video.name }}</span>
        <span v-if="app.currentSeg" class="mono">{{ shortName(app.currentSeg.index) }}</span>
        <span v-else class="muted">未切分</span>
      </div>

      <!-- 切分 / 导出进行中：覆盖半透明进度层 -->
      <div v-if="app.processing" class="job-overlay">
        <div class="job-card">
          <div class="job-stage">{{ (app.job && app.job.stage) || (app.video && app.video.status === 'analyzing' ? '正在切分…' : '正在处理…') }}</div>
          <div class="job-bar" :class="{ indeterminate: !app.job }">
            <i :style="app.job ? { width: app.progressPct + '%' } : {}"></i>
          </div>
          <div class="job-pct mono">{{ app.job ? app.progressPct + '%' : '' }}</div>
        </div>
      </div>
    </div>

    <div v-if="app.segments.length" class="timeline-box">
      <TimelineBar
        :segments="app.segments"
        :duration="(app.video && app.video.duration) || 0"
        :current-time="app.currentTime"
        :active-id="app.activeId"
        @seek="app.seek"
      />
    </div>

    <div class="player-bar">
      <template v-if="app.video">
        <span>{{ app.video.width }}×{{ app.video.height }}</span>
        <div class="sep"></div>
        <span>{{ fmtDuration(app.video.duration) }}</span>
        <div class="sep"></div>
        <span>共 {{ app.segments.length }} 段</span>
        <div class="sep"></div>
        <span>当前段 {{ app.currentSeg ? shortName(app.currentSeg.index) : '—' }}</span>
        <div class="spacer"></div>
        <span class="mono" :title="app.video.export_dir || '尚未导出'">
          {{ app.video.export_dir ? '已导出' : '未导出' }}
        </span>
        <button :disabled="!app.video.export_dir" @click="app.openFolder()">打开导出目录</button>
      </template>
      <span v-else class="muted">未选择素材 · 时间 {{ fmtTime(app.currentTime) }}</span>
    </div>
  </section>
</template>

<style scoped>
.timeline-box {
  flex-shrink: 0;
  padding: 0 18px 8px;
}

.job-overlay {
  position: absolute;
  inset: 0;
  z-index: 5;
  display: grid;
  place-items: center;
  background: rgba(8, 8, 11, 0.62);
  backdrop-filter: blur(2px);
}

.job-card {
  width: min(320px, calc(100% - 48px));
  padding: 18px 20px;
  border-radius: 12px;
  background: rgba(17, 20, 27, 0.94);
  border: 1px solid var(--line);
  text-align: center;
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.5);
}

.job-stage {
  font-size: 13px;
  color: var(--text);
  margin-bottom: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job-bar {
  height: 6px;
  border-radius: 999px;
  background: #0b0e14;
  overflow: hidden;
}

.job-bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #4f8cff, #7b5cff);
  transition: width 0.3s ease;
}

.job-bar.indeterminate i {
  width: 35%;
  animation: slide 1.1s ease-in-out infinite;
}

@keyframes slide {
  0% { margin-left: 0; }
  100% { margin-left: 65%; }
}

.job-pct {
  margin-top: 8px;
  font-size: 12px;
  color: var(--accent);
  min-height: 16px;
}
</style>
