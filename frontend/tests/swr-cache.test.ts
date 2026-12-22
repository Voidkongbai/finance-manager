import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { hasCsrf, request } from '../src/api/client'
import {
  auth,
  clearIdentity,
  ensureSession,
  resetSessionInitForTest,
  waitForServerSession,
} from '../src/composables/auth'
import { ledger } from '../src/composables/ledger'
import { agent, resetAgentState } from '../src/composables/agent'
import {
  clearCalendarMemoryCache,
  markCalendarCacheStale,
  seedCalendarMonthCache,
} from '../src/composables/calendar-cache'
import CalendarView from '../src/views/CalendarView.vue'
import {
  type CacheDriver,
  readCachedUser,
  saveAgentSnapshot,
  saveCachedUser,
  saveWorkspaceSnapshot,
  setCacheDriverForTest,
} from '../src/utils/local-cache'
import {
  dismissAppUpdate,
  registerServiceWorker,
  resetSwStateForTest,
  swUpdateAvailable,
} from '../src/utils/sw'

function createMemoryDriver(): CacheDriver & { store: Map<string, unknown> } {
  const store = new Map<string, unknown>()
  return {
    store,
    async get<T>(key: string): Promise<T | null> {
      return (store.get(key) as T | undefined) ?? null
    },
    async set<T>(key: string, value: T): Promise<void> {
      store.set(key, value)
    },
    async clear(): Promise<void> {
      store.clear()
    },
  }
}

describe('IndexedDB SWR 本地缓存与 /api/bootstrap 增量同步', () => {
  let driver: ReturnType<typeof createMemoryDriver>

  beforeEach(() => {
    driver = createMemoryDriver()
    setCacheDriverForTest(driver)
    resetSessionInitForTest()
    clearIdentity('')
    resetAgentState()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    setCacheDriverForTest(null)
    vi.unstubAllGlobals()
  })

  it('有本地快照时秒开渲染且不存 CSRF，后台单次 /api/bootstrap 增量合并并拦截写操作等待 CSRF', async () => {
    const expiresAt = Math.floor(Date.now() / 1000) + 3600
    await saveCachedUser({ id: 'u1', username: 'void', expires_at: expiresAt })
    await saveWorkspaceSnapshot('u1', {
      books: [{ id: 'l1', name: '日常', currency: 'CNY', owner_user_id: 'u1' }],
      activeLedgerId: 'l1',
      accounts: [],
      categories: [],
      globalBalances: { as_of: null, groups: [] },
      stats: null,
    })
    await saveAgentSnapshot('u1', {
      config: {
        configured: true,
        env_ready: true,
        config_error: '',
        base_url: 'https://api.example.com/v1',
        api_format: 'openai',
        model: 'demo-model',
        default_model: 'demo-model',
        has_key: true,
        key_hint: 'sk-••••1234',
        use_proxy: false,
        write_mode: 'smart',
        context_limit: 200000,
        allow_local_llm: false,
        proxy_default: null,
        updated_at: null,
      },
      summary: '',
      compactionCount: 0,
      contextTokens: 1200,
      contextLimit: 200000,
      messages: [
        {
          id: 10,
          role: 'assistant',
          content: '本地缓存的旧消息',
          tool_steps: [],
          cards: [
            {
              type: 'transaction_recorded',
              ledger_id: 'l1',
              ledger_name: '日常',
              currency: 'CNY',
              transaction_id: 'tx-1',
              kind: 'expense',
              kind_label: '支出',
              date: '2026-12-22',
              amount: '12.00',
              category_name: '餐饮',
              account_text: '零钱通',
              memo: '早餐',
              status: 'active',
            },
          ],
          created_at: '2026-12-22T01:00:00Z',
        },
      ],
      hasMore: true,
      nextBeforeId: 10,
    })

    // 确认缓存中不含任何 CSRF 凭据
    expect(JSON.stringify(Array.from(driver.store.entries()))).not.toContain('csrf')

    let resolveBootstrap!: (resp: Response) => void
    const requestedUrls: string[] = []
    let capturedWriteCsrf: string | null = null

    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.startsWith('/api/bootstrap')) {
          return new Promise<Response>((resolve) => {
            resolveBootstrap = resolve
          })
        }
        if (url === '/api/ledgers/l1/transactions') {
          capturedWriteCsrf = new Headers(init?.headers).get('X-CSRF-Token')
          return Promise.resolve(
            new Response(JSON.stringify({ ok: true }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(new Response('{}', { status: 200 }))
      }),
    )

    // 1. 冷启动进入 /agent：在 /api/bootstrap 尚未返回前就已秒开呈现本地缓存
    await ensureSession('/agent')
    expect(auth.ready).toBe(true)
    expect(auth.user?.username).toBe('void')
    expect(auth.hydratedFromCache).toBe(true)
    expect(hasCsrf()).toBe(false)
    expect(ledger.id).toBe('l1')
    expect(agent.messages).toHaveLength(1)
    expect(agent.messages[0].content).toBe('本地缓存的旧消息')
    expect(requestedUrls[0]).toContain('/api/bootstrap?')
    expect(requestedUrls[0]).toContain('include_agent=1')
    expect(requestedUrls[0]).toContain('agent_since_id=10')

    // 2. 在校验期间发起写操作，会自动等待拿到真实 CSRF 后才发出
    const pendingWrite = request('/api/ledgers/l1/transactions', {
      method: 'POST',
      json: { amount: '5.00' },
    })

    // 3. 服务端 bootstrap 返回增量新消息 + 将旧卡片 tx-1 标记为 void
    resolveBootstrap(
      new Response(
        JSON.stringify({
          user: { id: 'u1', username: 'void', expires_at: expiresAt },
          csrf_token: 'fresh-real-csrf',
          ledgers: [{ id: 'l1', name: '日常', currency: 'CNY', owner_user_id: 'u1' }],
          active_ledger_id: 'l1',
          accounts: [],
          categories: [],
          global_balances: { as_of: null, groups: [] },
          stats: null,
          agent_config: agent.config,
          agent_session: {
            mode: 'delta',
            summary: '',
            compaction_count: 0,
            context_tokens: 1500,
            context_limit: 200000,
            updated_at: '2026-12-22T02:00:00Z',
            messages: [
              {
                id: 11,
                role: 'assistant',
                content: '快捷指令刚刚同步的新记账',
                tool_steps: [],
                cards: [],
                created_at: '2026-12-22T02:00:00Z',
              },
            ],
            card_statuses: {
              pending_actions: {},
              voided_tx_ids: ['tx-1'],
            },
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    await waitForServerSession()
    await pendingWrite

    expect(auth.hydratedFromCache).toBe(false)
    expect(hasCsrf()).toBe(true)
    expect(capturedWriteCsrf).toBe('fresh-real-csrf')
    expect(agent.messages.map((m) => m.id)).toEqual([10, 11])
    expect(agent.messages[0].cards[0].status).toBe('void')
    expect(agent.hasMore).toBe(true)
    expect(agent.nextBeforeId).toBe(10)
  })

  it('后台 bootstrap 返回 401 或缓存用户已过期时立即清空本地缓存', async () => {
    // 场景 A：缓存用户已过期 -> 读取时直接清空并返回 null
    await saveCachedUser({
      id: 'u-old',
      username: 'old',
      expires_at: Math.floor(Date.now() / 1000) - 10,
    })
    expect(await readCachedUser()).toBeNull()
    expect(driver.store.size).toBe(0)

    // 场景 B：未过期缓存但服务端已撤销会话返回 401 -> 立刻清空本地缓存与内存
    const expiresAt = Math.floor(Date.now() / 1000) + 3600
    await saveCachedUser({ id: 'u2', username: 'alice', expires_at: expiresAt })
    await saveWorkspaceSnapshot('u2', {
      books: [{ id: 'l2', name: '私密账本', currency: 'CNY', owner_user_id: 'u2' }],
      activeLedgerId: 'l2',
      accounts: [],
      categories: [],
      globalBalances: null,
      stats: null,
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: '未登录' }), { status: 401 })),
    )

    await ensureSession('/')
    await waitForServerSession()

    expect(auth.user).toBeNull()
    expect(ledger.books).toEqual([])
    expect(driver.store.size).toBe(0)
  })

  it('Service Worker 以无缓存策略注册 /sw.js 并响应外壳更新消息', () => {
    resetSwStateForTest()
    const register = vi.fn().mockResolvedValue({})
    const listeners: Array<(event: { data?: unknown }) => void> = []
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        register,
        addEventListener: (type: string, fn: (event: { data?: unknown }) => void) => {
          if (type === 'message') listeners.push(fn)
        },
      },
    })

    registerServiceWorker(true)
    expect(register).toHaveBeenCalledWith('/sw.js', { scope: '/', updateViaCache: 'none' })
    expect(swUpdateAvailable.value).toBe(false)

    listeners.forEach((fn) => fn({ data: { type: 'APP_SHELL_UPDATED' } }))
    expect(swUpdateAvailable.value).toBe(true)

    dismissAppUpdate()
    expect(swUpdateAvailable.value).toBe(false)
  })

  it('日历页复用首页当月缓存 0ms 瞬出、静默预取上个月，且写后自动标记失效刷新', async () => {
    clearCalendarMemoryCache()
    auth.user = {
      id: 'u-cal',
      username: 'void',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }
    ledger.books = [{ id: 'l-cal', name: '日常', currency: 'CNY', owner_user_id: 'u-cal' }]
    ledger.id = 'l-cal'

    const decTx = {
      id: 'tx-dec-1',
      external_key: 'tx-dec-1',
      kind: 'expense' as const,
      date: '2026-12-22',
      occurred_time: '12:00',
      amount: '28.50',
      source_account_id: null,
      destination_account_id: null,
      category_id: null,
      refund_of_id: null,
      memo: '首页缓存的午饭',
      status: 'active' as const,
      void_reason: '',
    }
    const novTx = {
      ...decTx,
      id: 'tx-nov-1',
      external_key: 'tx-nov-1',
      date: '2026-11-01',
      amount: '66.00',
      memo: '预取的上月咖啡',
    }

    // 模拟首页「账本概览」已写入 2026-12 完整当月流水缓存
    seedCalendarMonthCache('u-cal', 'l-cal', '2026-12', [decTx])

    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.includes('start_date=2026-11-01')) {
          return new Response(JSON.stringify({ total: 1, limit: 200, offset: 0, items: [novTx] }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.includes('start_date=2026-12-01')) {
          return new Response(
            JSON.stringify({
              total: 1,
              limit: 200,
              offset: 0,
              items: [{ ...decTx, memo: '后台刷新后的最新午饭' }],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(JSON.stringify({ total: 0, limit: 200, offset: 0, items: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/calendar', component: CalendarView },
        { path: '/record', component: { template: '<div />' } },
      ],
    })
    await router.push('/calendar?date=2026-12-22')
    await router.isReady()

    const wrapper = mount(CalendarView, { global: { plugins: [router] } })

    // 1. 命中新鲜内存缓存：立即渲染 2026-12 明细，且未重复请求 2026-12
    expect(wrapper.text()).toContain('首页缓存的午饭')
    expect(requestedUrls.some((u) => u.includes('start_date=2026-12-01'))).toBe(false)

    // 2. 等待静默预取触发（120ms 后预拉上个月 2026-11）
    await vi.waitFor(
      () => expect(requestedUrls.some((u) => u.includes('start_date=2026-11-01'))).toBe(true),
      { timeout: 1500 },
    )

    // 3. 点击「上个月」按钮：由于 2026-11 已预取到 L1 新鲜缓存，0ms 瞬出且不重复请求 11 月
    const countBeforePrev = requestedUrls.filter((u) => u.includes('start_date=2026-11-01')).length
    await wrapper.find('button[aria-label="上个月"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('预取的上月咖啡'))
    expect(requestedUrls.filter((u) => u.includes('start_date=2026-11-01')).length).toBe(
      countBeforePrev,
    )

    // 4. 模拟外部写操作标记缓存过期，再切回「下个月（2026-12）」：先 0ms 保留旧数据并后台静默刷新为最新内容
    markCalendarCacheStale('l-cal')
    await wrapper.find('button[aria-label="下个月"]').trigger('click')
    await wrapper.find('button[aria-label="2026-12-22"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('后台刷新后的最新午饭'))
    wrapper.unmount()
  })
})
