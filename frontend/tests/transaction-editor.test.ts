import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import EntryList from '../src/components/EntryList.vue'
import { clearPending } from '../src/api/idempotency'
import { ledger } from '../src/composables/ledger'
import type { Account, Category, TransactionDetail } from '../src/types'

const account: Account = {
  id: 'stored-account',
  shared_account_id: 'shared-account',
  alias_ids: ['stored-account'],
  name: '合成账户',
  external_key: 'account',
  type: 'bank',
  opening_balance: '0.00',
  origin_ledger_name: '合成账本',
  origin_external_key: 'account',
}
const categories: Category[] = [
  { id: 'food', external_key: 'food', name: '餐饮', kind: 'expense', icon: 'food' },
  { id: 'salary', external_key: 'salary', name: '工资', kind: 'income', icon: 'tag' },
]

function transaction(kind: 'income' | 'expense'): TransactionDetail {
  return {
    id: 'existing',
    external_key: 'existing',
    kind,
    date: '2026-01-10',
    amount: '21.50',
    source_account_id: kind === 'expense' ? account.id : null,
    destination_account_id: kind === 'income' ? account.id : null,
    category_id: kind === 'income' ? 'salary' : 'food',
    refund_of_id: null,
    memo: '合成原流水',
    status: 'active',
    void_reason: '',
    revision: 'original',
    refunded_amount: '1.50',
    refundable_amount: '20.00',
  }
}

function mountRows(item: TransactionDetail) {
  Object.assign(ledger, {
    id: 'edit-book',
    accounts: [account],
    categories,
    loading: false,
    writing: false,
  })
  return mount(EntryList, {
    props: { rows: [item] },
    attachTo: document.body,
    global: {
      stubs: {
        ModalPanel: {
          props: ['title'],
          emits: ['close'],
          template:
            '<section role="dialog" :aria-label="title"><button @click="$emit(\'close\')">关闭</button><slot /></section>',
        },
      },
    },
  })
}

afterEach(() => {
  clearPending()
  vi.unstubAllGlobals()
})

it.each(['income', 'expense'] as const)('从原流水编辑并退款（%s）', async (kind) => {
  let item = transaction(kind)
  const refundText = kind === 'income' ? '退回收入' : '发起退款'
  const direction = kind === 'income' ? '资金流出' : '资金流入'
  const movementField = kind === 'income' ? 'source_account_id' : 'destination_account_id'
  let refundAttempts = 0
  const fetch = vi.fn(async (path: string, options: RequestInit) => {
    if (options.method === 'PUT') {
      item = {
        ...item,
        amount: '23.50',
        memo: '已编辑',
        revision: 'edited',
        refundable_amount: '22.00',
      }
      return Response.json(item)
    }
    if (options.method === 'POST') {
      if (++refundAttempts === 1) throw new TypeError('合成网络错误')
      item = { ...item, refunded_amount: '4.75', refundable_amount: '18.75' }
      return Response.json({ created: false })
    }
    if (path.endsWith('/existing')) return Response.json(item)
    if (path.endsWith('/categories')) return Response.json(categories)
    if (path.endsWith('/accounts')) return Response.json([account])
    return Response.json({})
  })
  vi.stubGlobal('fetch', fetch)
  const view = mountRows(item)
  try {
    const originalRow = view.get<HTMLButtonElement>('button.entry-row')
    originalRow.element.focus()
    expect(document.activeElement).toBe(originalRow.element)
    expect(originalRow.attributes('aria-haspopup')).toBe('dialog')
    expect(originalRow.text()).not.toContain('发起退款')
    originalRow.element.click()
    await flushPromises()
    const editForm = view.get('#transaction-edit-form')
    expect(editForm.get<HTMLInputElement>('[name=date]').element.value).toBe(item.date)
    expect(editForm.get<HTMLInputElement>('[name=amount]').element.value).toBe('21.50')
    expect(editForm.get<HTMLSelectElement>('[name=category_id]').element.value).toBe(
      item.category_id,
    )
    await editForm.get('[name=amount]').setValue('23.50')
    await editForm.get('[name=memo]').setValue('已编辑')
    await editForm.trigger('submit')
    await flushPromises()
    const editCall = fetch.mock.calls.find(([, options]) => options.method === 'PUT')
    expect(editCall?.[0]).toBe('/api/ledgers/edit-book/transactions/existing')
    expect(JSON.parse(String(editCall?.[1].body))).toMatchObject({
      revision: 'original',
      amount: '23.50',
      memo: '已编辑',
    })
    const refund = view.get('.transaction-refund')
    expect(refund.findAll('dt').map((label) => label.text())).toEqual(['原金额', '已退', '可退'])
    expect(refund.findAll('dd').map((amount) => amount.text())).toEqual(['23.50', '1.50', '22.00'])
    await view
      .findAll('button')
      .find((button) => button.text() === refundText)!
      .trigger('click')
    const form = view.get('#refund-form')
    expect(form.text()).toContain(direction)
    expect(form.get<HTMLInputElement>('[name=occurred_time]').element.value).toMatch(
      /^\d{2}:\d{2}$/,
    )
    expect(form.get<HTMLInputElement>('[name=amount]').element.value).toBe('22.00')
    expect(form.get<HTMLSelectElement>(`[name=${movementField}]`).element.value).toBe(
      account.shared_account_id,
    )
    await form.get('[name=occurred_time]').setValue('19:46')
    await form.get('[name=amount]').setValue('3.25')
    await form.trigger('submit')
    await flushPromises()
    expect(view.find('#refund-form').exists()).toBe(true)
    await form.trigger('submit')
    await flushPromises()
    const refundCalls = fetch.mock.calls
      .filter(([, options]) => options.method === 'POST')
      .map(([, options]) => JSON.parse(String(options.body)))
    expect(refundCalls).toHaveLength(2)
    expect(refundCalls[1]).toEqual(refundCalls[0])
    expect(refundCalls[0]).toMatchObject({
      kind: 'refund',
      refund_of_id: 'existing',
      [movementField]: account.shared_account_id,
      amount: '3.25',
      occurred_time: '19:46',
    })
    expect(
      view
        .get('.transaction-refund')
        .findAll('dd')
        .map((amount) => amount.text()),
    ).toEqual(['23.50', '4.75', '18.75'])
    expect(view.emitted('changed')).toHaveLength(2)
    await view.get('[role=dialog] button').trigger('click')
    expect(document.activeElement).toBe(originalRow.element)
  } finally {
    view.unmount()
  }
})

it('作废流水只显示详情，收入退回以流出金额展示', async () => {
  const item: TransactionDetail = {
    ...transaction('income'),
    kind: 'refund',
    refund_of_id: 'original',
    refund_original_kind: 'income',
    status: 'void',
    void_reason: '合成作废原因',
    refunded_amount: undefined,
    refundable_amount: undefined,
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(item)),
  )
  const view = mountRows(item)
  try {
    const row = view.get('button.entry-row')
    expect(row.text()).toContain('−21.50')
    await row.trigger('click')
    await flushPromises()
    expect(view.get('[role=dialog]').attributes('aria-label')).toBe('流水详情')
    expect(view.get('.transaction-details').text()).toContain('合成作废原因')
    expect(view.find('form').exists()).toBe(false)
  } finally {
    view.unmount()
  }
})

it('支持在流水列表展示精确到分钟的时间并在编辑表单中修改', async () => {
  const item: TransactionDetail = {
    ...transaction('expense'),
    occurred_time: '14:46',
  }
  const fetch = vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === 'PUT') {
      return Response.json({ ...item, occurred_time: '15:20', revision: 'edited-time' })
    }
    if (path.endsWith('/existing')) return Response.json(item)
    return Response.json([])
  })
  vi.stubGlobal('fetch', fetch)
  const view = mountRows(item)
  try {
    expect(view.find('.entry-time').text()).toBe('14:46')
    await view.get('button.entry-row').trigger('click')
    await flushPromises()
    expect(view.get('.transaction-summary').text()).toContain('2026-01-10 14:46')
    const timeInput = view.get<HTMLInputElement>('#transaction-edit-form [name=occurred_time]')
    expect(timeInput.element.value).toBe('14:46')
    await timeInput.setValue('15:20')
    await view.get('#transaction-edit-form').trigger('submit')
    await flushPromises()
    const putCall = fetch.mock.calls.find(([, options]) => options?.method === 'PUT')
    expect(JSON.parse(String(putCall?.[1]?.body))).toMatchObject({ occurred_time: '15:20' })
    expect(view.get('.transaction-summary').text()).toContain('2026-01-10 15:20')
  } finally {
    view.unmount()
  }
})
