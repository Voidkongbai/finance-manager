import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import PhysicalAssetsView from '../src/views/PhysicalAssetsView.vue'
import { clearPending } from '../src/api/idempotency'
import type { AssetDetail, Inventory } from '../src/utils/physical-assets'

const initial: AssetDetail = {
  id: 'fixture-asset',
  name: '合成镜头',
  category_id: 'other',
  location: '柜子',
  emoji: '',
  unit_price: '10.50',
  quantity: 2,
  purchase_date: '2026-11-10',
  tags: [],
  note: '',
  status: 'holding',
  status_date: null,
  revision: 1,
  created_at: '2026-11-20T00:00:00+00:00',
  updated_at: '2026-11-20T00:00:00+00:00',
  cost: '21.00',
  holding_days: 10,
  daily_cost: '2.10',
  latest_valuation: null,
  depreciation: null,
  valuations: [],
  history: [],
}

function inventory(item: AssetDetail): Inventory {
  return {
    currency: 'CNY',
    as_of: '2026-11-20',
    categories: [{ id: 'other', name: '其他', icon: 'tag' }],
    items: [item],
    summary: {
      records: 1,
      quantity: 2,
      cost: item.cost,
      appraised_value: null,
      unappraised: 1,
      daily_sum: item.daily_cost,
      daily_weighted: item.daily_cost,
      by_category: [],
    },
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  clearPending()
})

it('shows the per-item daily cost, opens its details, and refreshes it after editing', async () => {
  const edited = { ...initial, unit_price: '20.00', cost: '40.00', daily_cost: '4.00', revision: 2 }
  let item = initial
  const fetch = vi.fn(async (path: string, options: RequestInit) => {
    if (options.method === 'PUT') {
      expect(path).toBe('/api/assets/items/fixture-asset')
      expect(JSON.parse(options.body as string)).toMatchObject({
        unit_price: '20.00',
        quantity: 2,
        purchase_date: '2026-11-10',
        revision: 1,
      })
      item = edited
      return Response.json(item)
    }
    return Response.json(path === '/api/assets' ? inventory(item) : item)
  })
  vi.stubGlobal('fetch', fetch)
  const view = mount(PhysicalAssetsView, { attachTo: document.body })
  try {
    await flushPromises()
    const dialog = view.get<HTMLDialogElement>('dialog')
    Object.assign(dialog.element, {
      showModal: () => (dialog.element.open = true),
      close: () => (dialog.element.open = false),
    })
    expect(view.get('.physical-row').text()).toContain('¥2.10/天')
    await view.get('.physical-row').trigger('click')
    await flushPromises()
    expect(view.get('.asset-detail-cost').text()).toContain('购入总成本 ¥21.00 ÷ 10 天')
    const edit = view.findAll('dialog button').find((button) => button.text() === '编辑物件')!
    await edit.trigger('click')
    await view.get('dialog input[inputmode=decimal]').setValue('20.00')
    await view.get('dialog form').trigger('submit')
    await flushPromises()
    expect(view.get('.physical-row').text()).toContain('¥4.00/天')
    expect(view.get('.asset-detail-cost').text()).toContain('¥4.00/天')
    expect(view.text()).not.toContain('买租')
  } finally {
    view.unmount()
  }
})
