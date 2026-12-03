<script setup>
import { inject } from 'vue'

const app = inject('app')
</script>

<template>
  <nav class="rail">
    <div class="rail-item" :class="{ active: app.tab === 'media' }" @click="app.toggleTab('media')">
      <i class="ico">▤</i><span>素材</span>
    </div>
    <div class="rail-item" :class="{ active: app.tab === 'shot' }" @click="app.toggleTab('shot')">
      <i class="ico">▦</i><span>分镜</span>
    </div>
    <div class="rail-item" :class="{ active: app.tab === 'export' }" @click="app.toggleTab('export')">
      <i class="ico">⤒</i><span>导出</span>
    </div>
    <div class="rail-item" :class="{ active: app.tab === 'tasks' }" @click="app.toggleTab('tasks')">
      <i class="ico">≡</i><span>任务</span>
      <span v-if="app.hasRunning" class="rail-dot"></span>
    </div>
  </nav>
</template>
