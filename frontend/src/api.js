const BASE = '/api'

// 后端错误体统一是 { detail }：业务错误为字符串，FastAPI 校验错误（422）为数组，
// 这里统一转成可读文本，避免界面直接显示 [object Object]。
function errorMessage(data, fallback) {
  if (!data || !data.detail) return fallback
  if (typeof data.detail === 'string') return data.detail
  if (Array.isArray(data.detail)) {
    const parts = data.detail.map((d) => (d && d.msg) || '').filter(Boolean)
    return parts.length ? parts.join('；') : fallback
  }
  return fallback
}

async function request(path, options) {
  const res = await fetch(BASE + path, options)
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    try {
      const data = await res.json()
      msg = errorMessage(data, msg)
    } catch (e) { /* 忽略非 JSON 响应 */ }
    throw new Error(msg)
  }
  return res.json()
}

function jsonBody(method, payload) {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }
}

export const api = {
  listVideos: () => request('/videos'),
  getVideo: (id) => request(`/videos/${id}`),
  getWaveform: (id) => request(`/videos/${id}/waveform`),
  getJob: (id) => request(`/jobs/${id}`),
  listJobs: (status = '', limit = 0) => {
    const qs = []
    if (status) qs.push(`status=${encodeURIComponent(status)}`)
    if (limit) qs.push(`limit=${limit}`)
    return request('/jobs' + (qs.length ? `?${qs.join('&')}` : ''))
  },
  cancelJob: (id) => request(`/jobs/${id}/cancel`, { method: 'POST' }),
  deleteJob: (id) => request(`/jobs/${id}`, { method: 'DELETE' }),
  analyze: (id, body) => request(`/videos/${id}/analyze`, jsonBody('POST', body)),
  applySegments: (id, segments) => request(`/videos/${id}/segments`, jsonBody('POST', { segments })),
  setKeyframe: (id, index, time) =>
    request(`/videos/${id}/segments/${index}/keyframe`, jsonBody('POST', { time })),
  exportVideo: (id, body) => request(`/videos/${id}/export`, jsonBody('POST', body)),
  estimateExport: (id, body) => request(`/videos/${id}/export/estimate`, jsonBody('POST', body)),
  deleteVideo: (id) => request(`/videos/${id}`, { method: 'DELETE' }),
  openFolder: (id) => request(`/videos/${id}/open-folder`, { method: 'POST' }),
  getConfig: () => request('/config'),
  saveConfig: (payload) => request('/config', jsonBody('PUT', payload)),
  importPaths: (paths) => request('/import', jsonBody('POST', { paths })),
  pickDir: (mode, title, initial) =>
    request('/pick_dir', jsonBody('POST', { mode, title, initial })),
  thumbUrl: (id) => `${BASE}/videos/${id}/thumb`,
  // version 参数用于手动 K 帧后强制刷新同名的关键帧图片（浏览器会缓存）。
  keyframeUrl: (id, name, version) =>
    `${BASE}/videos/${id}/keyframes/${encodeURIComponent(name)}${version != null ? `?v=${version}` : ''}`,
  stripUrl: (id, name) => `${BASE}/videos/${id}/strip/${encodeURIComponent(name)}`,
  getStrip: (id, count = 16) => request(`/videos/${id}/strip?count=${count}`),
  clipUrl: (id, name) => `${BASE}/videos/${id}/clips/${encodeURIComponent(name)}`,
  fileUrl: (id) => `${BASE}/videos/${id}/file`,
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', `${BASE}/videos`)
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total)
      }
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try { resolve(JSON.parse(xhr.responseText)) } catch (e) { reject(new Error('响应解析失败')) }
        } else {
          let msg = `上传失败 (${xhr.status})`
          try {
            const data = JSON.parse(xhr.responseText)
            msg = errorMessage(data, msg)
          } catch (e) { /* ignore */ }
          reject(new Error(msg))
        }
      }
      xhr.onerror = () => reject(new Error('上传中断：服务可能已重启或连接断开，请确认服务在线后重新导入'))
      xhr.onabort = () => reject(new Error('上传已取消'))
      const fd = new FormData()
      fd.append('file', file)
      xhr.send(fd)
    })
  }
}

export function fmtTime(sec) {
  const value = Math.max(0, Number(sec) || 0)
  const h = Math.floor(value / 3600)
  const m = Math.floor((value % 3600) / 60)
  const s = Math.floor(value % 60)
  const tenth = Math.floor((value - Math.floor(value)) * 10)
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${tenth}`
}

export function fmtDuration(sec) {
  const value = Math.max(0, Number(sec) || 0)
  if (value < 60) return `${value.toFixed(1)} 秒`
  const m = Math.floor(value / 60)
  const s = Math.round(value % 60)
  return `${m} 分 ${s} 秒`
}

export function fmtSize(bytes) {
  const value = Number(bytes) || 0
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`
  return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export function fmtFree(bytes) {
  const value = Number(bytes) || 0
  if (!value) return '未知'
  return `${(value / 1024 / 1024 / 1024).toFixed(1)} GB`
}
