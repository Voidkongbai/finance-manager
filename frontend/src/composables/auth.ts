import { reactive } from 'vue'
import {
  ApiError,
  installBeforeWrite,
  installUnauthorized,
  readable,
  request,
  resetClient,
  setCsrf,
} from '../api/client'
import { clearPending } from '../api/idempotency'
import type { BootstrapPayload, Session, User } from '../types'
import {
  type AgentSnapshot,
  type WorkspaceSnapshot,
  clearLocalCache,
  readAgentSnapshot,
  readCachedUser,
  readWorkspaceSnapshot,
  saveCachedUser,
} from '../utils/local-cache'

export const auth = reactive({
  user: null as User | null,
  ready: false,
  busy: false,
  syncing: false,
  hydratedFromCache: false,
  bootstrapIncludesAgent: false,
  message: '',
})

export interface CacheHydrationContext {
  user: User
  workspace: WorkspaceSnapshot | null
  agent: AgentSnapshot | null
}

const resetListeners = new Set<() => void>()
const cacheHydrateListeners = new Set<(ctx: CacheHydrationContext) => void>()
const bootstrapListeners = new Set<(payload: BootstrapPayload) => void>()

let timer: ReturnType<typeof setTimeout> | undefined
let initial: Promise<void> | undefined
let serverVerifyPromise: Promise<void> | null = null

const channel =
  typeof BroadcastChannel === 'function' ? new BroadcastChannel('finance-auth-change') : null

export function onIdentityReset(fn: () => void) {
  resetListeners.add(fn)
}

export function onCacheHydrate(fn: (ctx: CacheHydrationContext) => void) {
  cacheHydrateListeners.add(fn)
}

export function onBootstrapApplied(fn: (payload: BootstrapPayload) => void) {
  bootstrapListeners.add(fn)
}

export function waitForServerSession(): Promise<void> {
  return serverVerifyPromise ?? Promise.resolve()
}

export function resetSessionInitForTest() {
  initial = undefined
  serverVerifyPromise = null
  auth.syncing = false
  auth.hydratedFromCache = false
  auth.bootstrapIncludesAgent = false
}

function scheduleExpiry(expiresAt: number) {
  clearTimeout(timer)
  timer = setTimeout(
    () => clearIdentity('会话已到期，请重新登录'),
    Math.max(0, expiresAt * 1000 - Date.now()),
  )
}

export function clearIdentity(message = '') {
  clearTimeout(timer)
  resetClient()
  clearPending()
  void clearLocalCache()
  auth.user = null
  auth.message = message
  auth.syncing = false
  auth.hydratedFromCache = false
  auth.bootstrapIncludesAgent = false
  resetListeners.forEach((fn) => fn())
  auth.ready = true
}

installUnauthorized(() => clearIdentity('会话已过期，请重新登录'))
installBeforeWrite(async () => {
  if (serverVerifyPromise) await serverVerifyPromise
})
channel?.addEventListener('message', () => clearIdentity('账号在其他页面改变，请重新登录'))

async function accept(data: Session) {
  resetClient()
  resetListeners.forEach((fn) => fn())
  auth.user = data.user
  setCsrf(data.csrf_token)
  auth.message = ''
  auth.hydratedFromCache = false
  auth.ready = true
  scheduleExpiry(data.user.expires_at)
  void saveCachedUser(data.user)
}

function lastServerMessageId(snapshot: AgentSnapshot | null): number | null {
  if (!snapshot?.messages?.length) return null
  for (let i = snapshot.messages.length - 1; i >= 0; i--) {
    const id = snapshot.messages[i].id
    if (typeof id === 'number' && Number.isInteger(id) && id > 0) return id
  }
  return null
}

function buildBootstrapUrl(
  targetPath: string,
  workspace: WorkspaceSnapshot | null,
  agentSnap: AgentSnapshot | null,
): string {
  const isAgentPage = targetPath === '/agent'
  const params = new URLSearchParams()
  if (workspace?.activeLedgerId) params.set('ledger_id', workspace.activeLedgerId)
  params.set('include_stats', isAgentPage ? '0' : '1')
  if (isAgentPage) {
    params.set('include_agent', '1')
    const sinceId = lastServerMessageId(agentSnap)
    if (sinceId !== null) {
      params.set('agent_since_id', String(sinceId))
      params.set('agent_compaction_count', String(agentSnap?.compactionCount ?? 0))
    }
  }
  const qs = params.toString()
  return qs ? `/api/bootstrap?${qs}` : '/api/bootstrap'
}

async function fetchAndApplyBootstrap(
  targetPath: string,
  cachedUser: User | null,
  workspace: WorkspaceSnapshot | null,
  agentSnap: AgentSnapshot | null,
) {
  auth.syncing = true
  auth.bootstrapIncludesAgent = targetPath === '/agent'
  try {
    const url = buildBootstrapUrl(targetPath, workspace, agentSnap)
    const data = await request<BootstrapPayload>(url, { quiet401: true })
    const sameHydratedUser = Boolean(
      cachedUser && auth.hydratedFromCache && auth.user?.id === data.user.id,
    )
    if (sameHydratedUser) {
      // 同用户缓存秒开后的无感校验：保留现有请求与视图状态，只注入真实 CSRF 并增量更新数据
      auth.user = data.user
      setCsrf(data.csrf_token)
      auth.message = ''
      auth.hydratedFromCache = false
      scheduleExpiry(data.user.expires_at)
      void saveCachedUser(data.user)
    } else {
      await accept(data)
    }
    bootstrapListeners.forEach((fn) => fn(data))
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      clearIdentity('')
      return
    }
    if (!auth.hydratedFromCache) {
      clearIdentity(readable(error))
    }
  } finally {
    auth.syncing = false
    auth.bootstrapIncludesAgent = false
    auth.ready = true
  }
}

export function ensureSession(targetPath = '/') {
  if (!initial) {
    initial = (async () => {
      const cachedUser = await readCachedUser()
      if (cachedUser) {
        const [workspace, agentSnap] = await Promise.all([
          readWorkspaceSnapshot(cachedUser.id),
          readAgentSnapshot(cachedUser.id),
        ])
        // 本地快照立即渲染，不阻塞路由与首屏展示
        auth.user = cachedUser
        auth.hydratedFromCache = true
        auth.message = ''
        auth.ready = true
        scheduleExpiry(cachedUser.expires_at)
        cacheHydrateListeners.forEach((fn) => fn({ user: cachedUser, workspace, agent: agentSnap }))
        serverVerifyPromise = fetchAndApplyBootstrap(targetPath, cachedUser, workspace, agentSnap)
        return
      }
      serverVerifyPromise = fetchAndApplyBootstrap(targetPath, null, null, null)
      await serverVerifyPromise
    })()
  }
  return initial
}

export async function login(username: string, password: string) {
  auth.busy = true
  auth.message = ''
  try {
    const pre = await request<{ csrf_token: string }>('/api/auth/csrf', { quiet401: true })
    const data = await request<Session>('/api/auth/login', {
      method: 'POST',
      json: { username, password },
      csrf: pre.csrf_token,
      quiet401: true,
    })
    await accept(data)
    channel?.postMessage('changed')
  } catch (error) {
    auth.message = readable(error)
    throw error
  } finally {
    auth.busy = false
  }
}

export async function logout() {
  auth.busy = true
  try {
    await request('/api/auth/logout', { method: 'POST' })
    clearIdentity('已退出登录')
    channel?.postMessage('changed')
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return
    auth.message = '退出尚未确认，请恢复网络后重试'
    throw error
  } finally {
    auth.busy = false
  }
}

export async function changePassword(old_password: string, new_password: string) {
  await request('/api/auth/password', { method: 'POST', json: { old_password, new_password } })
  clearIdentity('密码已修改，所有会话已退出')
  channel?.postMessage('changed')
}
