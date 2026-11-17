import { describe, it, expect, vi, beforeEach } from 'vitest'
import { request, resetClient, setCsrf, installUnauthorized } from '../src/api/client'
import { reserve, clearPending } from '../src/api/idempotency'
beforeEach(() => {
  resetClient()
  clearPending()
  vi.restoreAllMocks()
})
describe('财务请求与身份边界', () => {
  it('相同内容失败重试复用键，确认成功后换键', () => {
    const payload = { amount: '0.10', kind: 'expense' }
    const first = reserve('book-a', 'transaction', payload)
    expect(reserve('book-a', 'transaction', payload).key).toBe(first.key)
    expect(reserve('book-b', 'transaction', payload).key).not.toBe(first.key)
    first.confirm()
    expect(reserve('book-a', 'transaction', payload).key).not.toBe(first.key)
  })
  it('只用Cookie和CSRF，不转换金额字符串', async () => {
    setCsrf('synthetic-csrf')
    const fetcher = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetcher)
    await request('/api/ledgers/x/transactions', {
      method: 'POST',
      json: { amount: '999999999999.99' },
    })
    const init = fetcher.mock.calls[0][1]
    expect(init.credentials).toBe('same-origin')
    expect(init.headers.get('Authorization')).toBeNull()
    expect(init.headers.get('X-CSRF-Token')).toBe('synthetic-csrf')
    expect(JSON.parse(init.body).amount).toBe('999999999999.99')
  })
  it('身份切换后，即使旧网络返回也不能交付旧数据', async () => {
    let deliver!: (value: Response) => void
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>((resolve) => (deliver = resolve))),
    )
    const result = request('/api/ledgers')
    resetClient()
    deliver(new Response(JSON.stringify([{ name: 'old-user' }])))
    await expect(result).rejects.toMatchObject({ name: 'AbortError' })
  })
  it('401清理当前身份，登录失败不冒充有效会话', async () => {
    const clear = vi.fn()
    installUnauthorized(clear)
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(new Response(JSON.stringify({ detail: '会话过期' }), { status: 401 })),
    )
    await expect(request('/api/ledgers')).rejects.toMatchObject({ status: 401 })
    expect(clear).toHaveBeenCalledOnce()
    clear.mockClear()
    await expect(
      request('/api/auth/login', { method: 'POST', json: {}, quiet401: true }),
    ).rejects.toMatchObject({ status: 401 })
    expect(clear).not.toHaveBeenCalled()
  })
})

it('同一身份切换账本后旧响应也必须丢弃', async () => {
  const { ledger, scope, bookRequest } = await import('../src/composables/ledger')
  ledger.id = 'old-book'
  const old = scope()
  let deliver!: (r: Response) => void
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>((resolve) => (deliver = resolve))),
  )
  const pending = bookRequest('/balances', {}, old)
  ledger.id = 'new-book'
  deliver(new Response(JSON.stringify({ net_balance: '999.99' })))
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
})
