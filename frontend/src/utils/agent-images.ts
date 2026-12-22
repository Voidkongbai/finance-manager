import type { AgentImage, AgentImageMime } from '../types/agent'

export const MAX_AGENT_IMAGES = 4
const MAX_RAW_FILE_BYTES = 15 * 1024 * 1024
const MAX_DECODED_BYTES = Math.floor(3.5 * 1024 * 1024)
const COMPRESS_THRESHOLD_BYTES = 600 * 1024
const MAX_EDGE_WIDTH = 1600
const MAX_EDGE_HEIGHT = 2400

const ALLOWED_MIMES = new Set<AgentImageMime>([
  'image/jpeg',
  'image/png',
  'image/webp',
  'image/gif',
])

const EXT_TO_MIME: Record<string, AgentImageMime> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  webp: 'image/webp',
  gif: 'image/gif',
}

export function imageDataUrl(img: AgentImage): string {
  if (img.url) return img.url
  if (img.data) return `data:${img.media_type};base64,${img.data}`
  return ''
}

function resolveMime(file: File): AgentImageMime | null {
  const lowered = (file.type || '').toLowerCase()
  if (ALLOWED_MIMES.has(lowered as AgentImageMime)) return lowered as AgentImageMime
  const ext = (file.name || '').split('.').pop()?.toLowerCase() || ''
  return EXT_TO_MIME[ext] || null
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('读取图片失败，请重试'))
    reader.readAsDataURL(file)
  })
}

function parseDataUrl(
  dataUrl: string,
  fallbackMime: AgentImageMime,
): { media_type: AgentImageMime; data: string } {
  const match = dataUrl.match(/^data:([^;]+);base64,(.+)$/)
  if (!match) throw new Error('图片编码格式无效')
  const mime = ALLOWED_MIMES.has(match[1].toLowerCase() as AgentImageMime)
    ? (match[1].toLowerCase() as AgentImageMime)
    : fallbackMime
  return { media_type: mime, data: match[2].replace(/\s+/g, '') }
}

function estimateBase64Bytes(b64: string): number {
  const padding = b64.endsWith('==') ? 2 : b64.endsWith('=') ? 1 : 0
  return Math.max(0, Math.floor((b64.length * 3) / 4) - padding)
}

function maybeCompressDataUrl(
  dataUrl: string,
  mime: AgentImageMime,
  rawSize: number,
): Promise<string> {
  if (mime === 'image/gif' || typeof document === 'undefined' || typeof Image === 'undefined') {
    return Promise.resolve(dataUrl)
  }
  try {
    const probe = document.createElement('canvas')
    if (!probe.getContext || !probe.getContext('2d')) {
      return Promise.resolve(dataUrl)
    }
  } catch {
    return Promise.resolve(dataUrl)
  }
  return new Promise((resolve) => {
    const img = new Image()
    let settled = false
    const finish = (value: string) => {
      if (settled) return
      settled = true
      resolve(value)
    }
    const timer = setTimeout(() => finish(dataUrl), 4000)
    img.onload = () => {
      clearTimeout(timer)
      const w = img.naturalWidth || img.width
      const h = img.naturalHeight || img.height
      if (!w || !h) {
        finish(dataUrl)
        return
      }
      const scale = Math.min(1, MAX_EDGE_WIDTH / w, MAX_EDGE_HEIGHT / h)
      const needsResize = scale < 1
      const needsCompress = rawSize > COMPRESS_THRESHOLD_BYTES
      if (!needsResize && !needsCompress) {
        finish(dataUrl)
        return
      }
      try {
        const canvas = document.createElement('canvas')
        canvas.width = Math.max(1, Math.round(w * scale))
        canvas.height = Math.max(1, Math.round(h * scale))
        const ctx = canvas.getContext('2d')
        if (!ctx) {
          finish(dataUrl)
          return
        }
        ctx.fillStyle = '#ffffff'
        ctx.fillRect(0, 0, canvas.width, canvas.height)
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
        let encoded = canvas.toDataURL('image/jpeg', 0.85)
        const parsed1 = parseDataUrl(encoded, 'image/jpeg')
        if (estimateBase64Bytes(parsed1.data) > MAX_DECODED_BYTES) {
          encoded = canvas.toDataURL('image/jpeg', 0.7)
        }
        finish(encoded)
      } catch {
        finish(dataUrl)
      }
    }
    img.onerror = () => {
      clearTimeout(timer)
      finish(dataUrl)
    }
    img.src = dataUrl
  })
}

export async function prepareAgentImage(file: File): Promise<AgentImage> {
  const mime = resolveMime(file)
  if (!mime) {
    throw new Error('仅支持 JPG、PNG、WebP、GIF 格式图片')
  }
  if (file.size > MAX_RAW_FILE_BYTES) {
    throw new Error(`图片「${file.name || '未命名'}」超过 15MB，请先裁剪或压缩`)
  }
  const rawUrl = await readFileAsDataUrl(file)
  const finalUrl = await maybeCompressDataUrl(rawUrl, mime, file.size)
  const { media_type, data } = parseDataUrl(finalUrl, mime)
  if (estimateBase64Bytes(data) > MAX_DECODED_BYTES) {
    throw new Error(`图片「${file.name || '未命名'}」压缩后仍超过 3.5MB，请裁剪后再试`)
  }
  return {
    media_type,
    data,
    name: (file.name || '').slice(0, 120),
  }
}
