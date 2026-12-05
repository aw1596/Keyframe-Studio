<script setup>
import { inject } from 'vue'

const app = inject('app')

const STATUS_LABELS = {
  pending: '排队中',
  running: '进行中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消'
}

const TYPE_LABELS = { analyze: '切分', export: '导出', render: '重建关键帧' }

const isRunning = (j) => j.status === 'pending' || j.status === 'running'
const pct = (j) => Math.round((j.progress || 0) * 100)

const statusClass = (j) => {
  if (j.status === 'done') return 'done'
  if (j.status === 'error') return 'error'
  if (j.status === 'cancelled') return 'cancelled'
  return 'busy'
}
</script>

<template>
  <div class="panel-body">
    <div class="tasks-head">
      <span class="group-title" style="margin: 0">任务记录</span>
      <span class="muted">共 {{ app.jobs.length }} 个任务</span>
    </div>

    <div v-if="!app.jobs.length" class="empty-line">暂无任务</div>

    <div v-for="j in app.jobs" :key="j.id" class="task">
      <div class="task-top">
        <span class="task-name" :title="j.video_name">{{ j.video_name || '未知素材' }}</span>
        <span class="task-type">{{ TYPE_LABELS[j.type] || j.type }}</span>
        <span class="tag" :class="statusClass(j)">{{ STATUS_LABELS[j.status] || j.status }}</span>
      </div>

      <div class="bar"><i :style="{ width: pct(j) + '%' }"></i></div>

      <div class="task-foot">
        <span class="task-stage" :title="j.stage">{{ j.stage || '' }}</span>
        <span class="mono">{{ pct(j) }}%</span>
      </div>

      <div v-if="j.error" class="error-box">{{ j.error }}</div>

      <div class="task-actions">
        <button v-if="isRunning(j)" @click="app.cancelJob(j)">取消</button>
        <button v-else @click="app.deleteJob(j)">删除</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tasks-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
}

.task {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
}

.task:last-child {
  border-bottom: none;
}

.task-top {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.task-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
}

.task-type {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--sub);
}

.tag {
  flex-shrink: 0;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  background: var(--panel-3);
  border: 1px solid var(--line);
  color: var(--sub);
}

.tag.busy {
  color: var(--warn);
  border-color: rgba(240, 166, 42, 0.4);
  background: rgba(240, 166, 42, 0.1);
}

.tag.done {
  color: #9de8bd;
  border-color: rgba(47, 191, 113, 0.4);
  background: var(--keep-soft);
}

.tag.error {
  color: #ffb4ad;
  border-color: rgba(229, 86, 74, 0.4);
  background: var(--drop-soft);
}

.bar {
  height: 5px;
  margin-top: 7px;
  border-radius: 999px;
  background: #0b0e14;
  overflow: hidden;
}

.bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #4f8cff, #7b5cff);
  transition: width 0.3s ease;
}

.task-foot {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-top: 5px;
  font-size: 11px;
  color: var(--sub);
}

.task-stage {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.error-box {
  margin-top: 6px;
  padding: 7px 8px;
  border-radius: 6px;
  background: #2a1416;
  color: #ff9a9a;
  font-size: 11px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 140px;
  overflow: auto;
}

.task-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 6px;
}

.task-actions button {
  padding: 3px 9px;
  font-size: 11px;
}
</style>
