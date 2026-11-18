import { reactive } from 'vue'
import { request, identityGeneration } from '../api/client'
import { onIdentityReset } from './auth'
import type { Account, Category, GlobalBalances, Ledger, Statistics } from '../types'
export const ledger = reactive({
  books: [] as Ledger[],
  id: '',
  accounts: [] as Account[],
  categories: [] as Category[],
  globalBalances: null as GlobalBalances | null,
  stats: null as Statistics | null,
  loading: false,
  writing: false,
  error: '',
})
let epoch = 0,
  controller = new AbortController()
export const ledgerEpoch = () => epoch
function reset() {
  controller.abort()
  controller = new AbortController()
  epoch++
  ledger.id = ''
  ledger.accounts = []
  ledger.categories = []
  ledger.globalBalances = null
  ledger.stats = null
  ledger.error = ''
  ledger.loading = false
  ledger.writing = false
}
onIdentityReset(() => {
  reset()
  ledger.books = []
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
  if (!id) return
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
    Object.assign(ledger, { accounts, categories, globalBalances, stats })
  } finally {
    if (valid(c)) ledger.loading = false
  }
}
export async function mutate<T>(action: (c: ReturnType<typeof scope>) => Promise<T>) {
  if (ledger.writing) throw new Error('正在提交，请稍候')
  const c = scope()
  ledger.writing = true
  try {
    return await action(c)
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
