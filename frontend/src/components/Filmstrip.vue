<script setup>
import { inject, reactive } from 'vue'
import { api, fmtDuration } from '../api'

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
</script>

<template>
  <footer class="bin">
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
  </footer>
</template>

<style scoped>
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
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10px;
  color: #dde3ee;
  background: rgba(6, 8, 12, 0.7);
  backdrop-filter: blur(4px);
}

.meta {
  padding: 5px 8px 7px;
}

.cname {
  font-size: 11.5px;
  color: #c9cfdb;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.csub {
  margin-top: 2px;
  font-size: 10.5px;
  color: var(--sub);
}
</style>
