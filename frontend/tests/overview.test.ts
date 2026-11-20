import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { ledger } from '../src/composables/ledger'
import OverviewView from '../src/views/OverviewView.vue'

it('统计日期可一键查询，手填日期只在自定义中生效，保留所选账本', async () => {
  const original = { id: ledger.id, books: ledger.books, loading: ledger.loading }
  Object.assign(ledger, {
    id: 'daily',
    loading: false,
    books: [
      { id: 'daily', name: '示例日常', currency: 'CNY', owner_user_id: 'sample' },
      { id: 'travel', name: '示例旅行', currency: 'CNY', owner_user_id: 'sample' },
      { id: 'study', name: '示例学习', currency: 'CNY', owner_user_id: 'sample' },
    ],
  })
  const totals = {
    income: '10.00',
    gross_expense: '2.00',
    refunds: '0.00',
    net_expense: '2.00',
    net_income: '8.00',
  }
  const send = vi.fn(async (path: string) => {
    const query = new URL(path, 'http://localhost').searchParams
    const count = query.getAll('ledger_id').length || ledger.books.length
    const groups =
      query.has('start_date') || query.has('end_date')
        ? []
        : [
            {
              currency: 'CNY',
              ledger_count: count,
              start_date: null,
              end_date: null,
              total: totals,
              months: ['2024-01', '2024-02'].map((month) => ({ month, ...totals })),
              categories: [],
            },
          ]
    return Response.json({ ledger_count: count, groups })
  })
  vi.stubGlobal('fetch', send)
  vi.setSystemTime(new Date(2024, 1, 29, 23, 59))
  const view = mount(OverviewView, { attachTo: document.body })
  const button = (label: string) => view.findAll('button').find((item) => item.text() === label)!
  const start = 'input[name=start_date]'
  const end = 'input[name=end_date]'
  const lastQuery = () => new URL(send.mock.lastCall![0], 'http://localhost').searchParams
  const expectRange = (first: string | null, last: string | null) => {
    expect(lastQuery().get('start_date')).toBe(first)
    expect(lastQuery().get('end_date')).toBe(last)
  }
  const submit = async () => {
    await button('查看统计').trigger('click')
    await flushPromises()
  }

  try {
    await flushPromises()
    expect(lastQuery().getAll('ledger_id')).toEqual(['daily'])
    expectRange(null, null)
    expect(button('全部日期').attributes('aria-pressed')).toBe('true')
    expect(view.findAll('input[type=date]')).toHaveLength(0)
    expect(view.findAll('.trend-row > strong').map((item) => item.text())).toEqual([
      '2024-02',
      '2024-01',
    ])

    await view.get('input[value=travel]').setValue(true)
    await button('本月').trigger('click')
    await flushPromises()
    expect(lastQuery().getAll('ledger_id')).toEqual(['daily', 'travel'])
    expectRange('2024-02-01', '2024-02-29')
    expect(button('本月').attributes('aria-pressed')).toBe('true')
    expect(view.get('[role=status]').text()).toBe('2 本账本 · 2024-02-01 至 2024-02-29')
    expect(view.findAll('input[type=date]')).toHaveLength(0)
    await view.get('input[value=daily]').setValue(false)
    await submit()
    expect(lastQuery().getAll('ledger_id')).toEqual(['travel'])
    expectRange('2024-02-01', '2024-02-29')
    await view.get('input[value=daily]').setValue(true)

    vi.setSystemTime(new Date(2024, 11, 31, 23, 59))
    await button('本月').trigger('click')
    await flushPromises()
    expectRange('2024-12-01', '2024-12-31')
    await button('本年').trigger('click')
    await flushPromises()
    expectRange('2024-01-01', '2024-12-31')
    vi.setSystemTime(new Date(2025, 0, 1, 0, 1))
    await button('本年').trigger('click')
    await flushPromises()
    expectRange('2025-01-01', '2025-12-31')
    expect(button('本年').attributes('aria-pressed')).toBe('true')

    const callsBeforeCustom = send.mock.calls.length
    await button('自定义').trigger('click')
    expect(button('自定义').attributes('aria-pressed')).toBe('true')
    expect(view.get('.statistics-periods > .switch-group + button[type=submit]').text()).toBe(
      '查看统计',
    )
    expect(
      view.findAll('.statistics-periods > button + .range-panel input[type=date]'),
    ).toHaveLength(2)
    expect(send).toHaveBeenCalledTimes(callsBeforeCustom)
    await view.get(start).setValue('2023-04-03')
    await view.get(end).setValue('2023-04-02')
    await submit()
    expect(view.text()).toContain('开始日期不可晚于结束日期')
    expect(send).toHaveBeenCalledTimes(callsBeforeCustom)

    await view.get(start).setValue('')
    await submit()
    expectRange(null, '2023-04-02')
    expect(view.get('[role=status]').text()).toBe('2 本账本 · 不限开始日 至 2023-04-02')
    await view.get(start).setValue('2023-04-01')
    await view.get(end).setValue('')
    await submit()
    expectRange('2023-04-01', null)

    vi.setSystemTime(new Date(2025, 1, 15))
    await button('本月').trigger('click')
    await flushPromises()
    expectRange('2025-02-01', '2025-02-28')
    expect(view.findAll('input[type=date]')).toHaveLength(0)
    await button('全部日期').trigger('click')
    await flushPromises()
    expectRange(null, null)
    expect(lastQuery().getAll('ledger_id')).toEqual(['travel', 'daily'])
    await button('自定义').trigger('click')
    expect((view.get(start).element as HTMLInputElement).value).toBe('2023-04-01')

    await button('清空').trigger('click')
    expect(view.get('[role=status]').text()).toBe('请选择至少一本账本。')
    expect(button('查看统计').attributes('disabled')).toBeDefined()
    await button('全选').trigger('click')
    await submit()
    expect(lastQuery().getAll('ledger_id')).toEqual([])
    expectRange('2023-04-01', null)
    expect(view.get('[role=status]').text()).toBe('3 本账本 · 2023-04-01 至 不限结束日')
  } finally {
    view.unmount()
    vi.useRealTimers()
    vi.unstubAllGlobals()
    Object.assign(ledger, original)
  }
})
