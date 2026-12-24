import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi } from 'vitest'
import AlertMessage from '../src/components/AlertMessage.vue'
import EntryList from '../src/components/EntryList.vue'
import TransactionForm from '../src/components/TransactionForm.vue'
import ExcelView from '../src/views/ExcelView.vue'
import { ledger } from '../src/composables/ledger'
import type { Transaction } from '../src/types'
describe('组件的财务输入与导入门禁', () => {
  it('外部文字保持文字，不形成HTML节点', () => {
    const view = mount(AlertMessage, { props: { message: '<img src=x onerror=alert(1)>' } })
    expect(view.find('img').exists()).toBe(false)
    expect(view.text()).toContain('<img')
  })
  it('金额使用文本输入，不触发浮点转换', async () => {
    ledger.accounts = []
    ledger.categories = []
    ledger.loading = false
    ledger.writing = false
    const view = mount(TransactionForm)
    const amount = view.get('input[name=amount]')
    expect(amount.attributes('type')).toBe('text')
    await amount.setValue('999999999999.99')
    expect((amount.element as HTMLInputElement).value).toBe('999999999999.99')
    view.unmount()
  })
  it('未预览不能提交，更换文件不会沿用旧预览', async () => {
    ledger.loading = false
    ledger.writing = false
    const view = mount(ExcelView)
    expect(view.get('#commit-import').attributes('disabled')).toBeDefined()
    const input = view.get('#import-file')
    Object.defineProperty(input.element, 'files', {
      value: [new File(['not a workbook'], 'review.xlsx')],
      configurable: true,
    })
    await input.trigger('change')
    await flushPromises()
    expect(view.get('#commit-import').attributes('disabled')).toBeDefined()
    expect(view.get('#import-stage').text()).toBe('尚未预览')
    view.unmount()
  })
})

it.each([false, true])('普通记账可留空账户，转账和还款仍必填（快速记账 %s）', async (quick) => {
  const categories = [
    { id: 'food', external_key: 'food', name: '餐饮', kind: 'expense', icon: 'food' },
  ] as const
  Object.assign(ledger, {
    id: 'record-book',
    accounts: [],
    categories: [...categories],
    loading: false,
    writing: false,
  })
  const send = vi.fn(async (path: string, options: RequestInit) => {
    const data =
      options.method === 'POST' ? { created: true } : path.endsWith('/categories') ? categories : []
    return Response.json(data)
  })
  vi.stubGlobal('fetch', send)
  const view = mount(TransactionForm, { props: { quick }, global: { stubs: ['RouterLink'] } })
  try {
    expect(view.text()).not.toContain('退款')
    const choose = async (kind: string, label: string) => {
      if (quick) {
        await view
          .findAll('.record-kinds button')
          .find((button) => button.text() === label)!
          .trigger('click')
      } else {
        await view.get('select[name=kind]').setValue(kind)
      }
    }
    const source = 'select[name=source_account_id]'
    const destination = 'select[name=destination_account_id]'
    for (const [kind, label] of [
      ['transfer', '转账'],
      ['repayment', '还款'],
    ]) {
      await choose(kind, label)
      expect(view.get(source).attributes('required')).toBeDefined()
      expect(view.get(destination).attributes('required')).toBeDefined()
    }
    await choose('income', '收入')
    expect(view.get(destination).attributes('required')).toBeUndefined()
    await choose('expense', '支出')
    expect(view.get(source).attributes('required')).toBeUndefined()
    expect(view.get(source).text()).toBe('不指定账户')
    await view.get('input[name=amount]').setValue('12.34')
    if (quick) await view.get('input[name=category_choice]').setValue()
    else await view.get('select[name=category_id]').setValue('food')
    await view.get('form').trigger('submit')
    await flushPromises()
    const call = send.mock.calls.find(([, options]) => options.method === 'POST')
    expect(call?.[0]).toBe('/api/ledgers/record-book/transactions')
    const payload = JSON.parse(String(call?.[1].body))
    expect(payload).toMatchObject({ amount: '12.34', category_id: 'food', kind: 'expense' })
    expect(payload.occurred_time).toMatch(/^\d{2}:\d{2}$/)
    expect(payload).not.toHaveProperty('source_account_id')
    expect(payload).not.toHaveProperty('destination_account_id')
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('手动补记历史日期时发生时间默认留空，切回今日自动填充当前分钟', async () => {
  Object.assign(ledger, {
    id: 'record-book',
    accounts: [],
    categories: [{ id: 'food', external_key: 'food', name: '餐饮', kind: 'expense', icon: 'food' }],
    loading: false,
    writing: false,
  })
  const view = mount(TransactionForm, {
    props: { initialDate: '2025-01-01' },
    global: { stubs: ['RouterLink'] },
  })
  try {
    const timeInput = view.get<HTMLInputElement>('input[name=occurred_time]')
    expect(timeInput.element.value).toBe('')
    await timeInput.setValue('09:15')
    await view.get('input[name=date]').setValue('2025-01-02')
    expect(timeInput.element.value).toBe('09:15')
  } finally {
    view.unmount()
  }
})

it('历史流水显示已停用账户，留空流水显示未选账户', () => {
  const expense: Transaction = {
    id: 'expense',
    external_key: 'expense',
    kind: 'expense',
    date: '2026-01-01',
    amount: '1.00',
    source_account_id: null,
    destination_account_id: null,
    category_id: null,
    refund_of_id: null,
    memo: '',
    status: 'active',
    void_reason: '',
  }
  const view = mount(EntryList, {
    props: {
      rows: [
        expense,
        {
          ...expense,
          id: 'archive',
          source_account_id: 'old',
          source_account_archived_name: '旧账户',
        },
      ],
    },
  })
  expect(view.text()).toContain('未选账户')
  expect(view.text()).toContain('旧账户（已停用）')
  view.unmount()
})

it('旧文件的延迟预览成功不能启用新文件提交', async () => {
  ledger.id = 'preview-book'
  ledger.loading = false
  ledger.writing = false
  let deliver!: (r: Response) => void
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>((resolve) => (deliver = resolve))),
  )
  const view = mount(ExcelView),
    input = view.get('#import-file')
  Object.defineProperty(input.element, 'files', {
    value: [new File(['one'], 'one.xlsx')],
    configurable: true,
  })
  await input.trigger('change')
  await view.get('#import-form').trigger('submit')
  await flushPromises()
  Object.defineProperty(input.element, 'files', {
    value: [new File(['two'], 'two.xlsx')],
    configurable: true,
  })
  await input.trigger('change')
  deliver(
    new Response(
      JSON.stringify({
        dry_run: true,
        committed: false,
        counts: {
          accounts: { inserted: 1, skipped: 0 },
          categories: { inserted: 0, skipped: 0 },
          transactions: { inserted: 0, skipped: 0 },
        },
      }),
    ),
  )
  await flushPromises()
  expect(view.get('#commit-import').attributes('disabled')).toBeDefined()
  expect(view.get('#import-stage').text()).toBe('尚未预览')
  view.unmount()
})
