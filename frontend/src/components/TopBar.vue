<script setup>
import { inject } from 'vue'

const app = inject('app')

// 不在导出页时先跳到导出选项；已在导出页再点才开始导出
const onExport = () => {
  if (app.tab !== 'export') { app.tab = 'export'; return }
  app.runExport()
}
</script>

<template>
  <header class="topbar">
    <div class="logo">KS</div>
    <div class="brand">
      Keyframe Studio
      <span class="brand-sub">素材分镜 · 关键帧 · 片段导出</span>
    </div>
    <div class="spacer"></div>
    <div
      class="chip"
      :title="app.ffmpegOk ? 'ffmpeg 可用，可执行切分与导出' : '未检测到 ffmpeg，切分与导出将不可用'"
    >
      <span class="dot" :class="{ ok: app.ffmpegOk }"></span>
      <span>{{ app.ffmpegOk ? '引擎就绪' : '缺少 ffmpeg' }}</span>
    </div>
    <button class="primary" @click="onExport">导出</button>
  </header>
</template>
