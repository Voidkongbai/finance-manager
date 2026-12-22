import { reactive } from 'vue'
import { request, identityGeneration } from '../api/client'
import { auth, onBootstrapApplied, onCacheHydrate, onIdentityReset } from './auth'
import { saveWorkspaceSnapshot } from '../utils/local-cache'
import type { Account, Category, GlobalBalances, Ledger, Statistics } from '../types'

export const ledger = reactive({
  books: [] as Ledger[],
  id: '',
  accounts: [] as Account[],
  categories: [] as Category[],
  globalBalances: null as GlobalBalances | null,
  stats: null as Statistics | null,
  hydrated: false,
  loading: false,
  writing: false,
  error: '',
})

let epoch = 0
let controller = new AbortController()
let statsInflight: Promise<void> | null = null
const mutateListeners = new Set<(ledgerId: string) => void>()

export function onLedgerMutated(fn: (ledgerId: string) => void) {
  mutateListeners.add(fn)
}

function notifyLedgerMutated(ledgerId: string) {
  mutateListeners.forEach((fn) => fn(ledgerId))
}

export const ledgerEpoch = () => epoch

function persistWorkspace(userId?: string) {
  const uid = userId || auth.user?.id
  if (!uid) return
  void saveWorkspaceSnapshot(uid, {
    books: ledger.books,
    activeLedgerId: ledger.id,
    accounts: ledger.accounts,
    categories: ledger.categories,
    globalBalances: ledger.globalBalances,
    stats: ledger.stats,
  })
}

function reset() {
  controller.abort()
  controller = new AbortController()
  epoch++
  statsInflight = null
  ledger.id = ''
  ledger.accounts = []
  ledger.categories = []
  ledger.globalBalances = null
  ledger.stats = null
  ledger.hydrated = false
  ledger.error = ''
  ledger.loading = false
  ledger.writing = false
}

onIdentityReset(() => {
  reset()
  ledger.books = []
})

onCacheHydrate(({ workspace }) => {
  if (!workspace || !workspace.books.length) return
  ledger.books = workspace.books
  ledger.id = workspace.activeLedgerId || workspace.books[0]?.id || ''
  ledger.accounts = workspace.accounts || []
  ledger.categories = workspace.categories || []
  ledger.globalBalances = workspace.globalBalances ?? null
  ledger.stats = workspace.stats ?? null
  ledger.hydrated = true
  ledger.loading = false
})

onBootstrapApplied((payload) => {
  const previousStats = ledger.id === payload.active_ledger_id ? ledger.stats : null
  ledger.books = payload.ledgers
  ledger.id = payload.active_ledger_id
  ledger.accounts = payload.accounts
  ledger.categories = payload.categories
  ledger.globalBalances = payload.global_balances
  ledger.stats = payload.stats ?? previousStats
  ledger.hydrated = true
  ledger.loading = false
  persistWorkspace(payload.user.id)
})

export const currentBook = () => ledger.books.find((b) => b.id === ledger.id)

export function scope() {
  return { id: ledger.id, epoch, identity: identityGeneration(), signal: controller.signal }
}

export function valid(c: ReturnType<typeof scope>) {
  return (
    c.epoch === epoch &&
    c.id === ledger.id &&
    c.identity === identityGeneration() &&
    !c.signal.aborted
  )
}

export async function bookRequest<T>(
  suffix: string,
  options: Parameters<typeof request>[1] = {},
  c = scope(),
): Promise<T> {
  const data = await request<T>(`/api/ledgers/${encodeURIComponent(c.id)}${suffix}`, {
    ...options,
    signal: c.signal,
  })
  if (!valid(c)) throw new DOMException('账本已改变', 'AbortError')
  return data
}

export async function loadBooks() {
  const gen = identityGeneration()
  ledger.loading = true
  try {
    const books = await request<Ledger[]>('/api/ledgers')
    if (gen !== identityGeneration()) return
    ledger.books = books
    await selectBook(books[0]?.id ?? '')
  } finally {
    if (gen === identityGeneration()) ledger.loading = false
  }
}

export async function selectBook(id: string) {
  reset()
  ledger.id = id
  if (!id) {
    ledger.hydrated = true
    persistWorkspace()
    return
  }
  await refresh()
}

export async function refresh() {
  const c = scope()
  if (!c.id) return
  ledger.loading = true
  try {
    const [accounts, categories, globalBalances, stats] = await Promise.all([
      bookRequest<Account[]>('/accounts', {}, c),
      bookRequest<Category[]>('/categories', {}, c),
      request<GlobalBalances>('/api/balances', { signal: c.signal }),
      bookRequest<Statistics>('/statistics', {}, c),
    ])
    if (!valid(c)) return
    Object.assign(ledger, { accounts, categories, globalBalances, stats, hydrated: true })
    notifyLedgerMutated(c.id)
    persistWorkspace()
  } finally {
    if (valid(c)) ledger.loading = false
  }
}

export async function ensureStats() {
  if (!ledger.id || ledger.stats || statsInflight) return
  const c = scope()
  statsInflight = (async () => {
    try {
      const stats = await bookRequest<Statistics>('/statistics', {}, c)
      if (!valid(c)) return
      ledger.stats = stats
      persistWorkspace()
    } catch {
      // 后台补拉统计失败不阻断页面展示
    } finally {
      statsInflight = null
    }
  })()
  await statsInflight
}

export async function mutate<T>(action: (c: ReturnType<typeof scope>) => Promise<T>) {
  if (ledger.writing) throw new Error('正在提交，请稍候')
  const c = scope()
  ledger.writing = true
  try {
    const result = await action(c)
    notifyLedgerMutated(c.id)
    return result
  } finally {
    if (valid(c)) ledger.writing = false
  }
}

export const accountById = (id: string | null) =>
  id
    ? ledger.accounts.find((a) => a.shared_account_id === id || a.alias_ids.includes(id))
    : undefined

export const accountName = (id: string | null, archivedName?: string) =>
  archivedName ? `${archivedName}（已停用）` : (accountById(id)?.name ?? '—')

export const categoryById = (id: string | null) => ledger.categories.find((item) => item.id === id)

export const categoryName = (id: string | null) => categoryById(id)?.name ?? '—'
