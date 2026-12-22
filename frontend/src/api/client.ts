export class ApiError extends Error {
  constructor(
    message: string,
    public status = 0,
  ) {
    super(message)
  }
}
let controller = new AbortController(),
  generation = 0,
  csrfToken = '',
  onUnauthorized = () => {},
  beforeWriteHook: (() => Promise<void>) | null = null
const downloads = new Set<string>()
export function installUnauthorized(handler: () => void) {
  onUnauthorized = handler
}
export function installBeforeWrite(handler: (() => Promise<void>) | null) {
  beforeWriteHook = handler
}
export function setCsrf(value: string) {
  csrfToken = value
}
export function hasCsrf() {
  return Boolean(csrfToken)
}
export function resetClient() {
  controller.abort()
  controller = new AbortController()
  generation++
  csrfToken = ''
  downloads.forEach(URL.revokeObjectURL)
  downloads.clear()
}
export const identityGeneration = () => generation
export interface Options {
  method?: string
  json?: unknown
  body?: BodyInit
  signal?: AbortSignal
  blob?: boolean
  csrf?: string
  quiet401?: boolean
  timeoutMs?: number
}
export async function request<T>(path: string, options: Options = {}): Promise<T> {
  const isWrite = Boolean(options.method && !['GET', 'HEAD'].includes(options.method))
  if (isWrite && !options.csrf && !csrfToken && beforeWriteHook) {
    await beforeWriteHook()
  }
  const mine = generation
  const headers = new Headers()
  if (options.json !== undefined) headers.set('Content-Type', 'application/json')
  if (isWrite) headers.set('X-CSRF-Token', options.csrf ?? csrfToken)
  const signal = AbortSignal.any([
    controller.signal,
    ...(options.signal ? [options.signal] : []),
    AbortSignal.timeout(options.timeoutMs ?? 20000),
  ])
  let response: Response
  try {
    response = await fetch(path, {
      method: options.method ?? 'GET',
      headers,
      body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
      credentials: 'same-origin',
      cache: 'no-store',
      signal,
    })
  } catch (error) {
    if (controller.signal.aborted || options.signal?.aborted || mine !== generation)
      throw new DOMException('请求已取消', 'AbortError')
    throw new ApiError('网络连接未确认，请保留内容重试；相同流水会复用幂等键。')
  }
  if (mine !== generation) throw new DOMException('身份已改变', 'AbortError')
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    let message = '请求未成功，请稍后重试'
    if (data.issues?.length)
      message = data.issues
        .map(
          (i: { sheet: string; row: number; message: string }) =>
            `${i.sheet} · 第${i.row}行：${i.message}`,
        )
        .join('\n')
    else if (Array.isArray(data.detail))
      message = data.detail
        .map((i: { message?: string; msg?: string }) => i.message ?? i.msg)
        .join('\n')
    else if (typeof data.detail === 'string') message = data.detail
    if (response.status === 401 && !options.quiet401) onUnauthorized()
    throw new ApiError(message, response.status)
  }
  const result = options.blob ? await response.blob() : await response.json()
  if (mine !== generation) throw new DOMException('身份已改变', 'AbortError')
  return result as T
}
export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  downloads.add(url)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => {
    URL.revokeObjectURL(url)
    downloads.delete(url)
  }, 5000)
}
export function readable(error: unknown): string {
  return error instanceof Error && error.name !== 'AbortError' ? error.message : ''
}
export async function streamSsePost(
  path: string,
  json: unknown,
  onEvent: (event: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  if (!csrfToken && beforeWriteHook) {
    await beforeWriteHook()
  }
  const mine = generation
  const headers = new Headers({
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-CSRF-Token': csrfToken,
  })
  const merged = AbortSignal.any([controller.signal, ...(signal ? [signal] : [])])
  let response: Response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers,
      body: JSON.stringify(json),
      credentials: 'same-origin',
      cache: 'no-store',
      signal: merged,
    })
  } catch {
    if (controller.signal.aborted || signal?.aborted || mine !== generation)
      throw new DOMException('请求已取消', 'AbortError')
    throw new ApiError('与服务端的流式连接中断，请检查网络后重试')
  }
  if (mine !== generation) throw new DOMException('身份已改变', 'AbortError')
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const message =
      typeof data.detail === 'string'
        ? data.detail
        : Array.isArray(data.detail)
          ? data.detail
              .map((i: { message?: string; msg?: string }) => i.message ?? i.msg)
              .join('\n')
          : '请求未成功，请稍后重试'
    if (response.status === 401) onUnauthorized()
    throw new ApiError(message, response.status)
  }
  const reader = response.body?.getReader()
  if (!reader) return
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (mine !== generation) throw new DOMException('身份已改变', 'AbortError')
      if (value) buffer += decoder.decode(value, { stream: true })
      const chunks = buffer.split('\n\n')
      buffer = chunks.pop() ?? ''
      for (const chunk of chunks) {
        const lines = chunk.split('\n')
        const dataLines = lines.filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim())
        if (!dataLines.length) continue
        const payload = dataLines.join('\n')
        try {
          const parsed = JSON.parse(payload)
          if (parsed && typeof parsed === 'object') onEvent(parsed as Record<string, unknown>)
        } catch {
          // 忽略非 JSON 心跳块
        }
      }
      if (done) break
    }
  } finally {
    reader.releaseLock()
  }
}
