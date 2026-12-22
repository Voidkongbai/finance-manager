/**
 * 浏览器本地 IndexedDB SWR 快照缓存。
 * 安全红线：绝不存储 Cookie、CSRF Token 或密码；仅存储非凭据展示快照，且按 user_id 隔离，
 * 退出登录、会话过期或切换账号时立即全量清空。
 */
import type {
  Account,
  Category,
  GlobalBalances,
  Ledger,
  Statistics,
  Transaction,
  User,
} from '../types'
import type { AgentConfig, AgentMessage } from '../types/agent'

const DB_NAME = 'finance-manager-swr-v1'
const STORE_NAME = 'snapshots'
const DB_VERSION = 1
const IO_TIMEOUT_MS = 300
const MAX_CACHED_AGENT_MESSAGES = 30
const MAX_CACHED_DASHBOARD_ITEMS = 200

export interface CachedUserSnapshot {
  id: string
  username: string
  expires_at: number
  savedAt: number
}

export interface WorkspaceSnapshot {
  books: Ledger[]
  activeLedgerId: string
  accounts: Account[]
  categories: Category[]
  globalBalances: GlobalBalances | null
  stats: Statistics | null
  savedAt: number
}

export interface AgentSnapshot {
  config: AgentConfig | null
  summary: string
  compactionCount: number
  contextTokens: number
  contextLimit: number
  messages: AgentMessage[]
  hasMore: boolean
  nextBeforeId: number | null
  savedAt: number
}

export interface DashboardSnapshot {
  monthKey: string
  items: Transaction[]
  total: number
  fallbackRecent: boolean
  savedAt: number
}

export interface CalendarMonthSnapshot {
  month: string
  items: Transaction[]
  savedAt: number
}

export interface CacheDriver {
  get<T>(key: string): Promise<T | null>
  set<T>(key: string, value: T): Promise<void>
  clear(): Promise<void>
}

function withTimeout<T>(promise: Promise<T>, fallback: T): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  const guard = new Promise<T>((resolve) => {
    timer = setTimeout(() => resolve(fallback), IO_TIMEOUT_MS)
  })
  return Promise.race([promise, guard]).finally(() => {
    if (timer !== undefined) clearTimeout(timer)
  })
}

let dbPromise: Promise<IDBDatabase | null> | null = null

function openDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null)
  if (!dbPromise) {
    dbPromise = withTimeout(
      new Promise<IDBDatabase | null>((resolve) => {
        try {
          const req = indexedDB.open(DB_NAME, DB_VERSION)
          req.onupgradeneeded = () => {
            const db = req.result
            if (!db.objectStoreNames.contains(STORE_NAME)) {
              db.createObjectStore(STORE_NAME)
            }
          }
          req.onsuccess = () => resolve(req.result)
          req.onerror = () => resolve(null)
          req.onblocked = () => resolve(null)
        } catch {
          resolve(null)
        }
      }),
      null,
    )
  }
  return dbPromise
}

const indexedDbDriver: CacheDriver = {
  async get<T>(key: string): Promise<T | null> {
    const db = await openDb()
    if (!db) return null
    return withTimeout(
      new Promise<T | null>((resolve) => {
        try {
          const tx = db.transaction(STORE_NAME, 'readonly')
          const req = tx.objectStore(STORE_NAME).get(key)
          req.onsuccess = () => resolve((req.result as T | undefined) ?? null)
          req.onerror = () => resolve(null)
        } catch {
          resolve(null)
        }
      }),
      null,
    )
  },
  async set<T>(key: string, value: T): Promise<void> {
    const db = await openDb()
    if (!db) return
    await withTimeout(
      new Promise<void>((resolve) => {
        try {
          const tx = db.transaction(STORE_NAME, 'readwrite')
          tx.objectStore(STORE_NAME).put(value, key)
          tx.oncomplete = () => resolve()
          tx.onerror = () => resolve()
          tx.onabort = () => resolve()
        } catch {
          resolve()
        }
      }),
      undefined,
    )
  },
  async clear(): Promise<void> {
    const db = await openDb()
    if (!db) return
    await withTimeout(
      new Promise<void>((resolve) => {
        try {
          const tx = db.transaction(STORE_NAME, 'readwrite')
          tx.objectStore(STORE_NAME).clear()
          tx.oncomplete = () => resolve()
          tx.onerror = () => resolve()
          tx.onabort = () => resolve()
        } catch {
          resolve()
        }
      }),
      undefined,
    )
  },
}

let activeDriver: CacheDriver = indexedDbDriver

export function setCacheDriverForTest(driver: CacheDriver | null) {
  activeDriver = driver ?? indexedDbDriver
}

function plainClone<T>(value: T): T {
  try {
    return JSON.parse(JSON.stringify(value)) as T
  } catch {
    return value
  }
}

export async function readCachedUser(): Promise<User | null> {
  const cached = await activeDriver.get<CachedUserSnapshot>('last_user')
  if (!cached || !cached.id || !cached.expires_at) return null
  if (cached.expires_at * 1000 <= Date.now()) {
    await activeDriver.clear()
    return null
  }
  return {
    id: cached.id,
    username: cached.username,
    expires_at: cached.expires_at,
  }
}

export async function saveCachedUser(user: User): Promise<void> {
  const existing = await activeDriver.get<CachedUserSnapshot>('last_user')
  if (existing && existing.id !== user.id) {
    await activeDriver.clear()
  }
  await activeDriver.set<CachedUserSnapshot>('last_user', {
    id: user.id,
    username: user.username,
    expires_at: user.expires_at,
    savedAt: Date.now(),
  })
}

export async function readWorkspaceSnapshot(userId: string): Promise<WorkspaceSnapshot | null> {
  if (!userId) return null
  return activeDriver.get<WorkspaceSnapshot>(`u:${userId}:workspace`)
}

export async function saveWorkspaceSnapshot(
  userId: string,
  snapshot: Omit<WorkspaceSnapshot, 'savedAt'>,
): Promise<void> {
  if (!userId) return
  await activeDriver.set<WorkspaceSnapshot>(
    `u:${userId}:workspace`,
    plainClone({
      ...snapshot,
      savedAt: Date.now(),
    }),
  )
}

export async function readAgentSnapshot(userId: string): Promise<AgentSnapshot | null> {
  if (!userId) return null
  return activeDriver.get<AgentSnapshot>(`u:${userId}:agent`)
}

export async function saveAgentSnapshot(
  userId: string,
  snapshot: Omit<AgentSnapshot, 'savedAt'>,
): Promise<void> {
  if (!userId) return
  // 仅持久化已落库、非流式态的最近 30 条可见消息，且不写入大体积 Base64 原图
  const persistedMessages = snapshot.messages
    .filter((m) => !m.streaming && !(typeof m.id === 'string' && m.id.startsWith('local-')))
    .slice(-MAX_CACHED_AGENT_MESSAGES)
    .map((m) => ({
      ...m,
      images: m.images?.map((img) => ({
        media_type: img.media_type,
        name: img.name,
        ...(img.url ? { url: img.url } : {}),
      })),
    }))
  await activeDriver.set<AgentSnapshot>(
    `u:${userId}:agent`,
    plainClone({
      ...snapshot,
      messages: persistedMessages,
      savedAt: Date.now(),
    }),
  )
}

export async function readDashboardSnapshot(
  userId: string,
  ledgerId: string,
): Promise<DashboardSnapshot | null> {
  if (!userId || !ledgerId) return null
  return activeDriver.get<DashboardSnapshot>(`u:${userId}:dashboard:${ledgerId}`)
}

export async function saveDashboardSnapshot(
  userId: string,
  ledgerId: string,
  snapshot: Omit<DashboardSnapshot, 'savedAt'>,
): Promise<void> {
  if (!userId || !ledgerId) return
  await activeDriver.set<DashboardSnapshot>(
    `u:${userId}:dashboard:${ledgerId}`,
    plainClone({
      ...snapshot,
      items: snapshot.items.slice(0, MAX_CACHED_DASHBOARD_ITEMS),
      savedAt: Date.now(),
    }),
  )
}

export async function readCalendarMonthSnapshot(
  userId: string,
  ledgerId: string,
  month: string,
): Promise<CalendarMonthSnapshot | null> {
  if (!userId || !ledgerId || !month) return null
  return activeDriver.get<CalendarMonthSnapshot>(`u:${userId}:calendar:${ledgerId}:${month}`)
}

export async function saveCalendarMonthSnapshot(
  userId: string,
  ledgerId: string,
  month: string,
  items: Transaction[],
): Promise<void> {
  if (!userId || !ledgerId || !month) return
  await activeDriver.set<CalendarMonthSnapshot>(
    `u:${userId}:calendar:${ledgerId}:${month}`,
    plainClone({
      month,
      items,
      savedAt: Date.now(),
    }),
  )
}

export async function clearLocalCache(): Promise<void> {
  await activeDriver.clear()
}
