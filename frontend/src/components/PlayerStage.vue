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
        @timeupdate="app.onTimeUpdate($event.target.currentTime)"
        @play="app.onPlay()"
        @pause="app.onPause()"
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
      <!-- 预览控制：选中的片段自动循环，逐帧 / 快捷键辅助精确定位 -->
      <div class="play-bar">
        <button @click="app.togglePlay()">{{ app.playing ? '暂停' : '播放' }}</button>
        <button title="后退一帧（,）" @click="app.stepFrame(-1)">−1 帧</button>
        <button title="前进一帧（.）" @click="app.stepFrame(1)">+1 帧</button>
        <button
          class="kf-btn"
          title="把当前帧设为所选片段的关键帧（K）。先用 , / . 逐帧定位到你想要的那一帧"
          :disabled="app.processing || !(app.previewSeg || app.currentSeg)"
          @click="app.setKeyframeHere()"
        >⌖ 设为关键帧</button>
        <span v-if="app.previewSeg" class="loop-tag" title="正在循环该片段，点 × 取消">
          循环 {{ shortName(app.previewSeg.index) }}
          <button class="x" @click="app.previewSegId = ''">×</button>
        </span>
        <span class="spacer"></span>
        <span class="keys">空格 播放 · J 后退 · L 播放 · K 设关键帧 · 按住 → 2 倍速 · , / . 逐帧 · Ctrl+滚轮缩放</span>
      </div>

      <!-- 切点编辑工具条：所有操作先落本地草稿，应用后才重建关键帧 -->
      <div v-if="app.editMode" class="edit-bar">
        <span class="edit-hint">拖动切点调整边界 · 双击时间轴新增 · 双击切点合并</span>
        <span class="spacer"></span>
        <button :disabled="!app.editHistory.length || app.processing" @click="app.undoEdit()">撤销</button>
        <button :disabled="!app.editRedo.length || app.processing" @click="app.redoEdit()">重做</button>
        <button :disabled="!app.dirty || app.processing" @click="app.exitSegEdit()">放弃</button>
        <button class="primary" :disabled="!app.dirty || app.processing" @click="app.applySegEdits()">应用修改</button>
      </div>
      <TimelineBar
        :segments="app.segments"
        :duration="(app.video && app.video.duration) || 0"
        :current-time="app.currentTime"
        :active-id="app.activeId"
        :editable="app.canEditSegments"
        :min-duration="app.minSeg"
        :waveform="app.waveform"
        @seek="app.seek"
        @split="app.splitAt"
        @update-boundary="app.moveBoundary"
        @remove-boundary="app.mergeBoundary"
        @boundary-drag-start="app.beginBoundaryDrag"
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

.edit-bar,
.play-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  padding: 5px 8px;
  border-radius: 8px;
  background: var(--panel);
  border: 1px solid var(--line);
}

.edit-hint,
.keys {
  font-size: 11px;
  color: var(--sub);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.edit-bar .spacer,
.play-bar .spacer {
  flex: 1;
}

.edit-bar button,
.play-bar button {
  padding: 3px 9px;
  font-size: 11px;
  flex-shrink: 0;
}

.kf-btn {
  color: #ffd166;
  border-color: rgba(255, 209, 102, 0.45) !important;
  background: rgba(255, 209, 102, 0.08);
}

.kf-btn:hover:not(:disabled) {
  background: rgba(255, 209, 102, 0.2);
}

.loop-tag {
  align-items: center;
  gap: 4px;
  padding: 2px 4px 2px 8px;
  border-radius: 5px;
  font-size: 11px;
  color: #ffd166;
  border: 1px solid rgba(255, 209, 102, 0.4);
  background: rgba(255, 209, 102, 0.08);
  white-space: nowrap;
}

.loop-tag .x {
  padding: 0 4px;
  border: none;
  background: transparent;
  color: #ffd166;
  cursor: pointer;
  font-size: 13px;
  line-height: 1;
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
