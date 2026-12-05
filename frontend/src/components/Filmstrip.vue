<script setup>
import { computed, inject, reactive, watch } from 'vue'
import { api, fmtDuration, fmtTime } from '../api'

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

// ---------------------------------------------------------------- 分镜页画面条
// 底部显示当前选中视频的连续采样帧（电影胶片式画面带），
// 已分镜时在画面带上叠加段边界线和段号。
const isShot = computed(() => app.tab === 'shot')
const pad = (i) => String(i || 0).padStart(3, '0')

const strip = reactive({ loading: false, frames: [], duration: 0, error: '' })
let stripSeq = 0

async function loadStrip(id) {
  const seq = ++stripSeq
  strip.loading = !!id
  strip.frames = []
  strip.duration = 0
  strip.error = ''
  if (!id) return
  try {
    const res = await api.getStrip(id, 16)
    if (seq !== stripSeq) return
    strip.frames = res.frames || []
    strip.duration = res.duration || 0
  } catch (e) {
    if (seq === stripSeq) {
      strip.frames = []
      // 显示后端返回的真实失败原因，便于判断是源文件不可达还是其他问题
      strip.error = e?.message || '画面条生成失败'
    }
  } finally {
    if (seq === stripSeq) strip.loading = false
  }
}

watch(
  () => [app.tab, app.currentId],
  ([tab, id]) => {
    if (tab === 'shot' && id) loadStrip(id)
    else if (tab !== 'shot') stripSeq++
  },
  { immediate: true }
)

// 段边界标记：每段起点（首段从 0 开始不画线）
const segMarks = computed(() => {
  const dur = strip.duration
  if (!dur || !app.segments.length) return []
  return app.segments
    .filter((s) => s.start > 0.05)
    .map((s) => ({ id: s.id, index: s.index, pct: Math.min(100, (s.start / dur) * 100) }))
})

const cursorPct = computed(() => {
  if (!strip.duration) return 0
  return Math.min(100, Math.max(0, (app.currentTime / strip.duration) * 100))
})
</script>

<template>
  <footer class="bin">
    <!-- 分镜页：连续画面条（选中即显示，切分后叠加段边界） -->
    <template v-if="isShot">
      <div class="bin-head">
        <span class="title">分镜胶片 · {{ app.video ? app.video.name : '未选择素材' }}</span>
        <span v-if="app.video">
          {{
            app.segments.length
              ? `${app.segments.length} 段 · 点击画面定位，段号循环预览`
              : `未分镜 · 共 ${fmtDuration(app.video.duration)} · 切分后显示分段边界`
          }}
        </span>
      </div>
      <div class="bin-body">
        <div v-if="!app.video" class="bin-empty">先在右侧素材库选择视频</div>
        <div v-else-if="strip.loading" class="bin-empty">正在生成画面条…</div>
        <div v-else-if="strip.error" class="bin-empty" :title="strip.error">
          画面条生成失败：{{ strip.error }}
        </div>
        <div v-else-if="!strip.frames.length" class="bin-empty">画面条暂无可用帧</div>
        <div v-else class="film-band">
          <img
            v-for="(f, i) in strip.frames"
            :key="i"
            class="band-frame"
            :src="api.stripUrl(app.video.id, f.name)"
            :title="`定位到 ${fmtTime(f.t)}`"
            draggable="false"
            @click="app.seek(f.t)"
          />
          <!-- 播放位置指针 -->
          <div class="band-cursor" :style="{ left: cursorPct + '%' }"></div>
          <!-- 段边界线 + 段号（已分镜时） -->
          <template v-if="segMarks.length">
            <div
              v-for="m in segMarks"
              :key="m.id"
              class="band-segline"
              :style="{ left: m.pct + '%' }"
            >
              <span
                class="band-segno"
                title="循环预览该段"
                @click.stop="
                  app.seekSegment(app.segments.find((s) => s.id === m.id))
                "
              >#{{ pad(m.index) }}</span>
            </div>
          </template>
        </div>
      </div>
    </template>

    <!-- 其他页：素材条（原有） -->
    <template v-else>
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
    </template>
  </footer>
</template>

<style scoped>
/* 分镜页：连续画面条 */
.film-band {
  position: relative;
  display: flex;
  width: 100%;
  height: 76px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--line);
  background: #05070a;
}

.band-frame {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  object-fit: cover;
  cursor: pointer;
  opacity: 0.92;
  transition: opacity 0.12s ease;
}

.band-frame + .band-frame {
  border-left: 1px solid rgba(10, 12, 18, 0.8);
}

.band-frame:hover {
  opacity: 1;
}

/* 播放位置指针 */
.band-cursor {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: #ff5a5a;
  box-shadow: 0 0 6px rgba(255, 90, 90, 0.8);
  pointer-events: none;
}

/* 段边界线 */
.band-segline {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: var(--accent);
  pointer-events: none;
}

.band-segno {
  position: absolute;
  left: 3px;
  top: 4px;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10px;
  line-height: 15px;
  background: rgba(79, 140, 255, 0.9);
  color: #fff;
  pointer-events: auto;
  cursor: pointer;
}

.band-segno:hover {
  background: var(--accent);
}

/* 素材条卡片（其他页沿用） */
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
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10px;
  background: rgba(6, 8, 12, 0.72);
  color: #cfd6e4;
}

.meta {
  padding: 5px 8px 6px;
}

.cname {
  font-size: 11px;
  color: #c9cfdb;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.csub {
  font-size: 10.5px;
  color: var(--sub);
  margin-top: 2px;
}
</style>
