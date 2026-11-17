import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi } from 'vitest'
import AlertMessage from '../src/components/AlertMessage.vue'
import TransactionForm from '../src/components/TransactionForm.vue'
import ExcelView from '../src/views/ExcelView.vue'
import { ledger } from '../src/composables/ledger'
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
