import { reactive } from 'vue'
import {
  ApiError,
  installUnauthorized,
  readable,
  request,
  resetClient,
  setCsrf,
} from '../api/client'
import { clearPending } from '../api/idempotency'
import type { Session, User } from '../types'
export const auth = reactive({ user: null as User | null, ready: false, busy: false, message: '' })
const listeners = new Set<() => void>()
let timer: ReturnType<typeof setTimeout> | undefined, initial: Promise<void> | undefined
const channel =
  typeof BroadcastChannel === 'function' ? new BroadcastChannel('finance-auth-change') : null
export function onIdentityReset(fn: () => void) {
  listeners.add(fn)
}
export function clearIdentity(message = '') {
  clearTimeout(timer)
  resetClient()
  clearPending()
  auth.user = null
  auth.message = message
  listeners.forEach((fn) => fn())
  auth.ready = true
}
installUnauthorized(() => clearIdentity('会话已过期，请重新登录'))
channel?.addEventListener('message', () => clearIdentity('账号在其他页面改变，请重新登录'))
async function accept(data: Session) {
  resetClient()
  listeners.forEach((fn) => fn())
  auth.user = data.user
  setCsrf(data.csrf_token)
  auth.message = ''
  auth.ready = true
  clearTimeout(timer)
  timer = setTimeout(
    () => clearIdentity('会话已到期，请重新登录'),
    Math.max(0, data.user.expires_at * 1000 - Date.now()),
  )
}
export function ensureSession() {
  if (!initial)
    initial = (async () => {
      try {
        await accept(await request<Session>('/api/auth/session', { quiet401: true }))
      } catch (error) {
        clearIdentity(error instanceof ApiError && error.status === 401 ? '' : readable(error))
      } finally {
        auth.ready = true
      }
    })()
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
