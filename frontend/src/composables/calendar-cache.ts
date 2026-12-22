import { onIdentityReset } from './auth'
import { bookRequest, onLedgerMutated, scope, valid } from './ledger'
import { dateKey } from '../utils/finance'
import { readCalendarMonthSnapshot, saveCalendarMonthSnapshot } from '../utils/local-cache'
import type { Page, Transaction } from '../types'

const FRESH_TTL_MS = 60_000
const MAX_MEMORY_MONTHS = 24

interface MemoryMonthEntry {
  items: Transaction[]
  fetchedAt: number
  stale: boolean
}

const memoryCache = new Map<string, MemoryMonthEntry>()
const inflightRequests = new Map<string, Promise<Transaction[]>>()

function cacheKey(userId: string, ledgerId: string, month: string): string {
  return `${userId}:${ledgerId}:${month}`
}

function monthBounds(month: string): [string, string] {
  const first = new Date(month + '-01T12:00:00')
  const last = new Date(first.getTime())
  last.setMonth(first.getMonth() + 1, 0)
  return [dateKey(first), dateKey(last)]
}

function setMemoryEntry(key: string, items: Transaction[], stale = false) {
  if (memoryCache.has(key)) memoryCache.delete(key)
  memoryCache.set(key, { items, fetchedAt: Date.now(), stale })
  while (memoryCache.size > MAX_MEMORY_MONTHS) {
    const oldestKey = memoryCache.keys().next().value
    if (oldestKey !== undefined) memoryCache.delete(oldestKey)
    else break
  }
}

export function clearCalendarMemoryCache() {
  memoryCache.clear()
  inflightRequests.clear()
}

onIdentityReset(clearCalendarMemoryCache)
onLedgerMutated((ledgerId) => markCalendarCacheStale(ledgerId))

/**
 * 标记指定账本（或全部账本）的内存缓存为过期：
 * 保留已渲染快照用于 0ms SWR 展示，但下次访问时强制触发后台校验更新。
 */
export function markCalendarCacheStale(ledgerId?: string) {
  for (const [key, entry] of memoryCache.entries()) {
    if (!ledgerId || key.includes(`:${ledgerId}:`)) {
      entry.stale = true
    }
  }
}

/**
 * 从内存 L1 同步读取月度缓存（用于 0ms 瞬切，不触发空白闪烁）。
 */
export function peekCalendarMonthMemory(
  userId: string,
  ledgerId: string,
  month: string,
): { items: Transaction[]; fresh: boolean } | null {
  if (!ledgerId || !month) return null
  const key = cacheKey(userId || 'anon', ledgerId, month)
  const hit = memoryCache.get(key)
  if (!hit) return null
  const fresh = !hit.stale && Date.now() - hit.fetchedAt < FRESH_TTL_MS
  return { items: hit.items, fresh }
}

/**
 * 读取 IndexedDB L2 月度持久化快照，命中后同步回填 L1（标记为需后台校验）。
 */
export async function readCalendarMonthLocal(
  userId: string,
  ledgerId: string,
  month: string,
): Promise<Transaction[] | null> {
  if (!userId || !ledgerId || !month) return null
  const snap = await readCalendarMonthSnapshot(userId, ledgerId, month)
  if (!snap) return null
  const key = cacheKey(userId, ledgerId, month)
  if (!memoryCache.has(key)) {
    setMemoryEntry(key, snap.items, true)
  }
  return snap.items
}

/**
 * 复用首页「账本概览」已拉取的完整当月有效流水，直接写入 L1 + L2，消除首次切入日历的等待。
 */
export function seedCalendarMonthCache(
  userId: string,
  ledgerId: string,
  month: string,
  items: Transaction[],
) {
  if (!ledgerId || !month) return
  const key = cacheKey(userId || 'anon', ledgerId, month)
  setMemoryEntry(key, items, false)
  if (userId) {
    void saveCalendarMonthSnapshot(userId, ledgerId, month, items)
  }
}

/**
 * 拉取指定月份的完整有效流水（自动合并同月并发请求，完成后回写 L1 + L2 缓存）。
 */
export function fetchCalendarMonth(
  userId: string,
  month: string,
  currentScope = scope(),
  force = false,
): Promise<Transaction[]> {
  const ledgerId = currentScope.id
  const key = cacheKey(userId || 'anon', ledgerId, month)
  const inflightKey = `${key}:${currentScope.epoch}:${currentScope.identity}`

  if (!force) {
    const existing = inflightRequests.get(inflightKey)
    if (existing) return existing
  }

  const [start, end] = monthBounds(month)
  const task = (async () => {
    const entries: Transaction[] = []
    let offset = 0
    do {
      const data = await bookRequest<Page<Transaction>>(
        '/transactions?' +
          new URLSearchParams({
            start_date: start,
            end_date: end,
            status: 'active',
            limit: '200',
            offset: String(offset),
          }),
        {},
        currentScope,
      )
      if (!valid(currentScope)) throw new DOMException('账本已改变', 'AbortError')
      entries.push(...data.items)
      offset += data.items.length
      if (!data.items.length || offset >= data.total) break
    } while (true)

    setMemoryEntry(key, entries, false)
    if (userId) {
      void saveCalendarMonthSnapshot(userId, ledgerId, month, entries)
    }
    return entries
  })()

  inflightRequests.set(inflightKey, task)
  void task.finally(() => {
    if (inflightRequests.get(inflightKey) === task) {
      inflightRequests.delete(inflightKey)
    }
  })
  return task
}

export function shiftMonthKey(month: string, step: number): string {
  const date = new Date(month + '-01T12:00:00')
  date.setMonth(date.getMonth() + step)
  return dateKey(date).slice(0, 7)
}

/**
 * 静默预取相邻月份（已处于新鲜 L1 缓存或已有在途请求则直接跳过）。
 */
export function prefetchCalendarMonth(userId: string, month: string, currentScope = scope()) {
  if (!currentScope.id || !month) return
  const mem = peekCalendarMonthMemory(userId, currentScope.id, month)
  if (mem?.fresh) return
  void fetchCalendarMonth(userId, month, currentScope).catch(() => {
    // 后台预取失败静默忽略，不打扰用户
  })
}
