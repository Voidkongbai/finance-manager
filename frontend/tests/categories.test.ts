import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import EntryList from '../src/components/EntryList.vue'
import StatisticsGroup from '../src/components/StatisticsGroup.vue'
import TransactionForm from '../src/components/TransactionForm.vue'
import { ledger, selectBook } from '../src/composables/ledger'
import type { Category } from '../src/types'
import { categoryGlyph } from '../src/utils/category-icons'
import CategoriesView from '../src/views/CategoriesView.vue'

enableAutoUnmount(afterEach)
afterEach(async () => {
  await selectBook('')
  vi.unstubAllGlobals()
})

it('新增和编辑分类共用图标选项，保存后按回读值显示', async () => {
  const legacy: Category = {
    id: 'legacy',
    external_key: 'legacy',
    name: '餐饮',
    kind: 'expense',
    icon: 'food',
  }
  const saved = [legacy]
  const fetch = vi.fn((path: string, options: RequestInit) => {
    if (options.method === 'POST') {
      const item = { ...JSON.parse(String(options.body)), id: 'new' } as Category
      saved.push(item)
      return Response.json({ item, created: true })
    }
    if (options.method === 'PATCH') {
      const item = saved[1]
      item.icon = JSON.parse(String(options.body)).icon
      return Response.json(item)
    }
    return Response.json(path.endsWith('/categories') ? saved : [])
  })
  vi.stubGlobal('fetch', fetch)
  await selectBook('test-book')

  const view = mount(CategoriesView)
  const dialog = view.get<HTMLDialogElement>('dialog')
  Object.assign(dialog.element, {
    showModal: () => (dialog.element.open = true),
    close: () => (dialog.element.open = false),
  })
  const form = view.get('#category-form')
  const picker = form.get<HTMLSelectElement>('select[name=icon]')
  const choices = (select: HTMLSelectElement) => Array.from(select.options, ({ value }) => value)
  for (const option of picker.element.options) {
    expect(option.textContent).toContain(categoryGlyph(option.value))
  }
  expect(view.get('[aria-label="修改餐饮图标"]').text()).toBe('🍴餐饮')
  await form.get('input[name=name]').setValue('工作日晚餐')
  await picker.setValue('takeout')
  await form.trigger('submit')
  await flushPromises()
  expect(view.get('[aria-label="修改工作日晚餐图标"]').text()).toBe('🥡工作日晚餐')

  await view.get('[aria-label="修改工作日晚餐图标"]').trigger('click')
  expect(dialog.element.open).toBe(true)
  const editPicker = dialog.get<HTMLSelectElement>('select[name=icon]')
  expect(choices(editPicker.element)).toEqual(choices(picker.element))
  expect(editPicker.element.value).toBe('takeout')
  await editPicker.setValue('coffee')
  await dialog.get('form').trigger('submit')
  await flushPromises()
  expect(dialog.element.open).toBe(false)
  expect(ledger.categories.find(({ id }) => id === 'new')?.icon).toBe('coffee')
  expect(view.get('[aria-label="修改工作日晚餐图标"]').text()).toBe('☕工作日晚餐')
  await selectBook('test-book')
  expect(view.get('[aria-label="修改工作日晚餐图标"]').text()).toBe('☕工作日晚餐')
})

it('新图标可在记账、流水和统计中显示', () => {
  const coffee = {
    id: 'coffee',
    external_key: 'coffee',
    name: '咖啡',
    kind: 'expense',
    icon: 'coffee',
  } satisfies Category
  ledger.categories = [coffee]
  const record = mount(TransactionForm, { props: { quick: true } })
  expect(record.get('.category-options').text()).toContain('☕咖啡')

  const entries = mount(EntryList, {
    props: {
      rows: [
        {
          id: 'purchase',
          external_key: 'purchase',
          kind: 'expense',
          date: '2026-01-10',
          amount: '10.00',
          category_id: coffee.id,
          source_account_id: null,
          destination_account_id: null,
          refund_of_id: null,
          memo: '',
          status: 'active',
          void_reason: '',
        },
      ],
    },
  })
  expect(entries.get('.entry-icon').text()).toBe('☕')

  const total = {
    income: '0.00',
    gross_expense: '10.00',
    refunds: '0.00',
    net_expense: '10.00',
    net_income: '-10.00',
  }
  const stats = mount(StatisticsGroup, {
    props: {
      stats: {
        currency: 'CNY',
        ledger_count: 1,
        start_date: null,
        end_date: null,
        months: [],
        total,
        categories: [{ ...total, category_id: coffee.id, ...coffee }],
      },
    },
  })
  expect(stats.text()).toContain('☕ 咖啡')
})
