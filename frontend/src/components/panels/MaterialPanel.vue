<script setup>
import { inject, onUnmounted, reactive, ref } from 'vue'
import { api, fmtDuration } from '../../api'

const app = inject('app')

// 缩略图加载失败的素材用深色占位
const failed = reactive({})

// 「选择素材」下拉菜单：选文件 / 选文件夹，点击面板其他区域时自动收起
const pickMenuOpen = ref(false)
const pickWrap = ref(null)

function togglePickMenu() {
  pickMenuOpen.value = !pickMenuOpen.value
}

function pickAndClose(mode) {
  pickMenuOpen.value = false
  app.pickPaths(mode)
}

function onDocClick(e) {
  if (pickWrap.value && !pickWrap.value.contains(e.target)) pickMenuOpen.value = false
}
document.addEventListener('mousedown', onDocClick)
onUnmounted(() => document.removeEventListener('mousedown', onDocClick))
</script>

<template>
  <div class="panel-body">
    <div class="group-title">导入素材</div>
    <div class="row import-row">
      <input
        v-model="app.inputPath"
        type="text"
        class="mono"
        spellcheck="false"
        placeholder="视频或文件夹路径"
        @keyup.enter="app.importPathInput()"
      />
      <div ref="pickWrap" class="pick-wrap">
        <button :disabled="app.pickingDir" @click="togglePickMenu">
          {{ app.pickingDir ? '选择中…' : '选择素材' }}
        </button>
        <div v-if="pickMenuOpen" class="pick-menu">
          <button class="pick-item" @click="pickAndClose('files')">选择文件…</button>
          <button class="pick-item" @click="pickAndClose('dir')">选择文件夹…</button>
        </div>
      </div>
    </div>
    <button
      class="primary mt"
      style="width: 100%"
      :disabled="app.importing || !app.inputPath.trim()"
      @click="app.importPathInput()"
    >
      {{ app.importing ? `导入中 ${app.importPct}%` : '导入' }}
    </button>

    <div class="hint">
      支持 mp4 / mov / mkv / avi / webm 等格式；可直接拖拽或粘贴视频；路径导入引用原文件，不复制。
    </div>

    <div v-if="app.importing" class="import-bar">
      <i :style="{ width: app.importPct + '%' }"></i>
    </div>

    <div class="group-title">已导入 {{ app.videos.length }}</div>
    <div v-if="!app.videos.length" class="empty-line">暂无素材，先导入视频</div>
    <div v-else class="media-grid">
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
  </div>
</template>

<style scoped>
<style scoped>
.import-row {
  display: flex;
  gap: 8px;
}

.import-row input {
  flex: 1;
  min-width: 0;
}

/* 「选择素材」按钮 + 下拉菜单 */
.pick-wrap {
  position: relative;
  flex-shrink: 0;
}

.pick-menu {
  position: absolute;
  top: calc(100% + 4px);
  right: 0;
  min-width: 128px;
  background: #1a202b;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 4px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  z-index: 30;
}

.pick-item {
  display: block;
  width: 100%;
  text-align: left;
  background: none;
  border: 0;
  border-radius: 6px;
  padding: 7px 10px;
  color: var(--text);
  font-size: 12.5px;
  cursor: pointer;
  white-space: nowrap;
}

.pick-item:hover {
  background: rgba(79, 140, 255, 0.14);
}

.import-bar {
  height: 5px;
  border-radius: 999px;
  background: #0b0e14;
  overflow: hidden;
}

.import-bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #4f8cff, #7b5cff);
  transition: width 0.25s ease;
}

.media-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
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
  margin-top: 2px;
  font-size: 10px;
  color: var(--sub);
}
</style>
