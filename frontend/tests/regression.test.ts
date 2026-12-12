import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ModalPanel from '../src/components/ModalPanel.vue'
import TransactionForm from '../src/components/TransactionForm.vue'
import { ledger } from '../src/composables/ledger'
import type { Account } from '../src/types'
import { calendarAmount } from '../src/utils/finance'

describe('边界与交互回归测试', () => {
  it('calendarAmount 在千/万/亿进位边界不出现 10千 或 10000万', () => {
    expect(calendarAmount(994_999n)).toBe('9.9千')
    expect(calendarAmount(995_000n)).toBe('1万')
    expect(calendarAmount(999_950n)).toBe('1万')
    expect(calendarAmount(1_000_000n)).toBe('1万')
    expect(calendarAmount(9_999_499_999n)).toBe('9999.5万')
    expect(calendarAmount(9_999_500_000n)).toBe('1亿')
    expect(calendarAmount(10_000_000_000n)).toBe('1亿')
  })

  it('记一笔切换至还款时自动清空非信用卡目标账户，且键盘输入 0 后再按数字直接替换', async () => {
    const bank: Account = {
      id: 'bank-1',
      shared_account_id: 'shared-bank',
      alias_ids: ['bank-1'],
      external_key: 'bank',
      name: '工资卡',
      type: 'bank',
      opening_balance: '0.00',
      origin_ledger_name: '日常',
      origin_external_key: 'bank',
    }
    const credit: Account = {
      id: 'credit-1',
      shared_account_id: 'shared-credit',
      alias_ids: ['credit-1'],
      external_key: 'credit',
      name: '信用卡',
      type: 'credit',
      opening_balance: '0.00',
      origin_ledger_name: '日常',
      origin_external_key: 'credit',
    }
    Object.assign(ledger, {
      id: 'book-1',
      accounts: [bank, credit],
      categories: [],
      loading: false,
      writing: false,
    })

    const view = mount(TransactionForm, {
      props: { quick: true },
      global: { stubs: ['RouterLink'] },
    })
    try {
      const clickKind = async (label: string) => {
        await view
          .findAll('.record-kinds button')
          .find((b) => b.text() === label)!
          .trigger('click')
      }
      await clickKind('收入')
      await view.get('select[name=destination_account_id]').setValue('shared-bank')
      expect(view.get<HTMLSelectElement>('select[name=destination_account_id]').element.value).toBe(
        'shared-bank',
      )

      await clickKind('还款')
      expect(view.get<HTMLSelectElement>('select[name=destination_account_id]').element.value).toBe(
        '',
      )

      const key = (symbol: string) =>
        view
          .findAll('.keypad-grid button')
          .find((b) => b.text() === symbol)!
          .trigger('click')
      await key('0')
      await key('5')
      expect(view.get<HTMLInputElement>('input[name=amount]').element.value).toBe('5')
    } finally {
      view.unmount()
    }
  })

  it('ModalPanel 仅在按下与抬起均位于遮罩层时关闭，防止框选拖出误关闭', async () => {
    const view = mount(ModalPanel, {
      props: { open: false, title: '测试弹窗' },
      slots: { default: '<p class="inner">内容</p>' },
    })
    try {
      const dialog = view.get('dialog')
      // Simulate pointerdown on inner content, then click bubbling to dialog backdrop
      await view.get('.inner').trigger('pointerdown')
      await dialog.trigger('click')
      expect(view.emitted('close')).toBeUndefined()

      // Simulate genuine backdrop click (pointerdown + click both on dialog)
      await dialog.trigger('pointerdown')
      await dialog.trigger('click')
      expect(view.emitted('close')).toHaveLength(1)
    } finally {
      view.unmount()
    }
  })
})
