import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ledger } from '../src/composables/ledger'
import { dateKey } from '../src/utils/finance'
import TransactionsView from '../src/views/TransactionsView.vue'
import DashboardView from '../src/views/DashboardView.vue'
import type { Transaction } from '../src/types'

function makeTx(id: string, date: string, amount = '12.50', categoryId = 'cat-food'): Transaction {
  return {
    id,
    external_key: `ext-${id}`,
    kind: 'expense',
    date,
    occurred_time: '12:30',
    amount,
    source_account_id: 'acc-1',
    destination_account_id: null,
    category_id: categoryId,
    refund_of_id: null,
    memo: `流水 ${id}`,
    status: 'active',
    void_reason: '',
  }
}

function seedLedger() {
  ledger.id = 'book-1'
  ledger.books = [{ id: 'book-1', name: '日常', currency: 'CNY', owner_user_id: 'u-1' }]
  ledger.accounts = [
    {
      id: 'acc-1',
      shared_account_id: 'sacc-1',
      alias_ids: ['acc-1'],
      external_key: 'lqt',
      name: '零钱通',
      type: 'bank',
      origin_ledger_name: '日常',
      origin_external_key: 'lqt',
      opening_balance: '1000.00',
    },
  ]
  ledger.categories = [
    { id: 'cat-food', external_key: 'food', name: '餐饮日常', kind: 'expense', icon: 'meal' },
    { id: 'cat-fruit', external_key: 'fruit', name: '水果零食', kind: 'expense', icon: 'fruit' },
    { id: 'cat-salary', external_key: 'salary', name: '工资薪水', kind: 'income', icon: 'salary' },
  ]
  ledger.globalBalances = {
    as_of: null,
    groups: [
      {
        currency: 'CNY',
        net_balance: '888.00',
        assets: '888.00',
        liabilities: '0.00',
        items: [],
      },
    ],
  }
  ledger.stats = {
    currency: 'CNY',
    start_date: null,
    end_date: null,
    total: {
      income: '5000.00',
      gross_expense: '1200.00',
      refunds: '0.00',
      net_expense: '1200.00',
      net_income: '3800.00',
    },
    months: [],
    categories: [],
  }
}

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/transactions', component: { template: '<div />' } },
      { path: '/record', component: { template: '<div />' } },
      { path: '/accounts', component: { template: '<div />' } },
      { path: '/assets', component: { template: '<div />' } },
      { path: '/recurring', component: { template: '<div />' } },
    ],
  })
}

describe('TransactionsView 分类筛选与跳转页码', () => {
  beforeEach(() => {
    seedLedger()
  })

  it('支持按收支分类筛选、类型联动与跳转到指定页码', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        const parsed = new URL(url, 'http://localhost')
        const offset = Number(parsed.searchParams.get('offset') || '0')
        const cat = parsed.searchParams.get('category_id') || ''
        const total = cat ? 25 : 65
        const item = makeTx(
          `tx-${offset}-${cat || 'all'}`,
          '2026-12-21',
          '18.00',
          cat || 'cat-food',
        )
        return new Response(JSON.stringify({ total, limit: 20, offset, items: [item] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )

    const router = makeRouter()
    const wrapper = mount(TransactionsView, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(wrapper.find('#page-info').text()).toBe('第 1 / 4 页'))

    // 默认同时展示支出分类与收入分类分组
    const optgroups = wrapper.findAll('select[name="category_id"] optgroup')
    expect(optgroups.map((g) => g.attributes('label'))).toEqual(['支出分类', '收入分类'])

    // 选择收入分类，再切类型到支出，应自动清空不匹配的分类
    await wrapper.find('select[name="category_id"]').setValue('cat-salary')
    expect((wrapper.find('select[name="category_id"]').element as HTMLSelectElement).value).toBe(
      'cat-salary',
    )
    await wrapper.find('select[name="kind"]').setValue('expense')
    expect((wrapper.find('select[name="category_id"]').element as HTMLSelectElement).value).toBe('')
    expect(wrapper.findAll('select[name="category_id"] option').map((o) => o.text())).toEqual([
      '全部分类',
      '餐饮日常',
      '水果零食',
    ])

    // 切到转账时禁用分类筛选
    await wrapper.find('select[name="kind"]').setValue('transfer')
    expect((wrapper.find('select[name="category_id"]').element as HTMLSelectElement).disabled).toBe(
      true,
    )

    // 切回全部类型并按餐饮日常筛选
    await wrapper.find('select[name="kind"]').setValue('')
    await wrapper.find('select[name="category_id"]').setValue('cat-food')
    await wrapper.find('#tx-filter').trigger('submit')
    await vi.waitFor(() => expect(wrapper.find('#page-info').text()).toBe('第 1 / 2 页'))
    expect(requestedUrls.at(-1)).toContain('category_id=cat-food')

    // 重置筛选恢复 4 页，并测试跳页与越界夹紧
    const resetBtn = wrapper
      .findAll('.filter-actions button')
      .find((b) => b.text().trim() === '重置')
    await resetBtn!.trigger('click')
    await vi.waitFor(() => expect(wrapper.find('#page-info').text()).toBe('第 1 / 4 页'))

    await wrapper.find('#tx-page-jump').setValue('3')
    await wrapper.find('.pagination-jump').trigger('submit')
    await vi.waitFor(() => {
      expect(wrapper.find('#page-info').text()).toBe('第 3 / 4 页')
      expect(wrapper.find('.transaction-register').attributes('aria-busy')).toBe('false')
    })
    expect(requestedUrls.at(-1)).toContain('offset=40')

    await wrapper.find('#tx-page-jump').setValue('99')
    await wrapper.find('.pagination-jump').trigger('submit')
    await vi.waitFor(() => {
      expect(wrapper.find('#page-info').text()).toBe('第 4 / 4 页')
      expect(wrapper.find('.transaction-register').attributes('aria-busy')).toBe('false')
    })
    expect(requestedUrls.at(-1)).toContain('offset=60')
    expect((wrapper.find('#tx-page-jump').element as HTMLInputElement).value).toBe('4')

    vi.unstubAllGlobals()
  })
})

describe('DashboardView 覆盖本月与月初兜底', () => {
  beforeEach(() => {
    seedLedger()
  })

  it('默认加载整个本月流水并在超过 200 笔时支持加载更多', async () => {
    const requestedUrls: string[] = []
    const today = new Date()
    const expectedStart = dateKey(new Date(today.getFullYear(), today.getMonth(), 1))
    const expectedEnd = dateKey(new Date(today.getFullYear(), today.getMonth() + 1, 0))

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        const parsed = new URL(url, 'http://localhost')
        const offset = Number(parsed.searchParams.get('offset') || '0')
        if (offset === 0) {
          return new Response(
            JSON.stringify({
              total: 3,
              limit: 200,
              offset: 0,
              items: [makeTx('m-1', expectedStart), makeTx('m-2', expectedStart)],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(
          JSON.stringify({
            total: 3,
            limit: 200,
            offset: 2,
            items: [makeTx('m-2', expectedStart), makeTx('m-3', expectedStart)],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    const router = makeRouter()
    const wrapper = mount(DashboardView, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('共 3 笔'))
    expect(wrapper.text()).toContain('本月流水')
    expect(requestedUrls[0]).toContain(`start_date=${expectedStart}`)
    expect(requestedUrls[0]).toContain(`end_date=${expectedEnd}`)
    expect(requestedUrls[0]).toContain('limit=200')

    const moreBtn = wrapper.find('.dashboard-more button')
    expect(moreBtn.exists()).toBe(true)
    expect(moreBtn.text()).toContain('已显示 2 / 3 笔')
    await moreBtn.trigger('click')

    await vi.waitFor(() => expect(wrapper.find('.dashboard-more').exists()).toBe(false))
    expect(wrapper.findAll('.entry-row')).toHaveLength(3)
    expect(requestedUrls[1]).toContain('offset=2')
    vi.unstubAllGlobals()
  })

  it('本月无流水时自动兜底展示最近 20 笔并给出提示', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.includes('start_date=')) {
          return new Response(JSON.stringify({ total: 0, limit: 200, offset: 0, items: [] }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        return new Response(
          JSON.stringify({
            total: 2,
            limit: 20,
            offset: 0,
            items: [makeTx('prev-1', '2026-11-28'), makeTx('prev-2', '2026-11-25')],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    const router = makeRouter()
    const wrapper = mount(DashboardView, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('本月暂无流水，已为你展示最近 2 笔'))
    expect(wrapper.find('.dashboard-entries h2').text()).toBe('最近流水')
    expect(wrapper.findAll('.entry-row')).toHaveLength(2)
    expect(requestedUrls[1]).toContain('limit=20')
    vi.unstubAllGlobals()
  })
})
