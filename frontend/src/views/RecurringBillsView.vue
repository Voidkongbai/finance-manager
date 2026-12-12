<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { readable } from '../api/client'
import { reserve } from '../api/idempotency'
import AccountSelect from '../components/AccountSelect.vue'
import AlertMessage from '../components/AlertMessage.vue'
import ModalPanel from '../components/ModalPanel.vue'
import {
  accountName,
  bookRequest,
  categoryById,
  categoryName,
  currentBook,
  ledger,
  mutate,
  refresh,
} from '../composables/ledger'
import type { RecurringBill, RecurringBillSettings, RecurringIntervalUnit } from '../types'
import { categoryGlyph } from '../utils/category-icons'
import { cents, dateKey, decimal, money, validDateKey } from '../utils/finance'

const today = dateKey()
const month = ref(today.slice(0, 7))
const bills = ref<RecurringBill[]>([])
const loading = ref(false)
const error = ref('')
const notice = ref('')
const editing = ref<RecurringBill | null>(null)
const editorOpen = ref(false)
const editorError = ref('')
const settings = ref<RecurringBillSettings>({
  name: '',
  amount: '',
  account_id: '',
  category_id: '',
})
const firstDue = ref(today)
const frequency = ref<RecurringIntervalUnit | 'custom'>('month')
const intervalUnit = ref<RecurringIntervalUnit>('month')
const intervalCount = ref(1)
const paying = ref<RecurringBill | null>(null)
const paidDate = ref('')
const paidAmount = ref('')
const payError = ref('')

const expenseCategories = computed(() =>
  ledger.categories.filter((category) => category.kind === 'expense'),
)
const currency = computed(() => currentBook()?.currency ?? '')
const pendingTotal = computed(() => sum('pending'))
const paidTotal = computed(() => sum('paid'))
type ScheduledEntry = RecurringBill & { due_date: string }
const plans = computed(() => {
  const groups = new Map<string, { bill: RecurringBill; entries: ScheduledEntry[] }>()
  for (const item of bills.value) {
    let group = groups.get(item.id)
    if (!group) {
      group = { bill: item, entries: [] }
      groups.set(item.id, group)
    }
    if (item.due_date) group.entries.push({ ...item, due_date: item.due_date })
  }
  return [...groups.values()]
})
const frequencies = { day: '每天', week: '每周', month: '每月', year: '每年' }
const units = { day: '天', week: '周', month: '个月', year: '年' }
const labels = {
  paid: '已入账',
  pending: '待确认',
  paused: '已暂停',
  void: '流水已作废',
  not_started: '未开始',
  not_due: '本月无计划扣款',
}

function sum(mode: 'pending' | 'paid') {
  let total = 0n
  for (const bill of bills.value) {
    if (mode === 'paid' && bill.status === 'paid' && bill.paid_amount)
      total += cents(bill.paid_amount)
    if (mode === 'pending' && bill.active && ['pending', 'void'].includes(bill.status))
      total += cents(bill.amount)
  }
  return money(decimal(total))
}

let loadVersion = 0
async function load() {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  try {
    const result = await bookRequest<{ items: RecurringBill[] }>(
      '/recurring-bills?month=' + month.value,
    )
    if (version === loadVersion) bills.value = result.items
  } catch (failure) {
    if (version === loadVersion) error.value = readable(failure)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

function setMonth(candidate: string) {
  if (validDateKey(candidate + '-01')) month.value = candidate
}

function chooseMonthInput(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.value && validDateKey(input.value + '-01')) {
    month.value = input.value
  } else {
    input.value = month.value
  }
}

function shiftMonth(delta: number) {
  const date = new Date(month.value + '-01T12:00:00')
  date.setMonth(date.getMonth() + delta)
  setMonth(dateKey(date).slice(0, 7))
}

watch(
  month,
  () => {
    bills.value = []
    notice.value = ''
    void load()
  },
  { immediate: true },
)

function details(bill: RecurringBill): RecurringBillSettings {
  return {
    name: bill.name,
    amount: bill.amount,
    account_id: bill.account_id,
    category_id: bill.category_id,
  }
}

function openEditor(bill: RecurringBill | null = null) {
  editing.value = bill
  settings.value = bill ? details(bill) : { name: '', amount: '', account_id: '', category_id: '' }
  firstDue.value = bill?.first_due_date ?? today
  intervalUnit.value = bill?.interval_unit ?? 'month'
  intervalCount.value = bill?.interval_count ?? 1
  frequency.value = intervalCount.value === 1 ? intervalUnit.value : 'custom'
  editorError.value = ''
  editorOpen.value = true
}

async function save() {
  editorError.value = ''
  notice.value = ''
  const bill = editing.value
  const interval =
    frequency.value === 'custom'
      ? { interval_unit: intervalUnit.value, interval_count: intervalCount.value }
      : { interval_unit: frequency.value, interval_count: 1 }
  try {
    await mutate(async (context) => {
      if (bill) {
        await bookRequest(
          '/recurring-bills/' + bill.id,
          {
            method: 'PUT',
            json: { ...settings.value, ...interval, active: bill.active },
          },
          context,
        )
      } else {
        const payload = { ...settings.value, ...interval, first_due_date: firstDue.value }
        const pending = reserve(context.id, 'recurring-bill', payload)
        await bookRequest(
          '/recurring-bills',
          {
            method: 'POST',
            json: { ...payload, external_key: pending.key },
          },
          context,
        )
        pending.confirm()
      }
      editorOpen.value = false
      await load()
      notice.value = bill ? '账单设置已更新。' : '周期账单已添加。'
    })
  } catch (failure) {
    editorError.value = readable(failure)
  }
}

async function toggle(bill: RecurringBill) {
  notice.value = ''
  error.value = ''
  try {
    await mutate(async (context) => {
      await bookRequest(
        '/recurring-bills/' + bill.id,
        {
          method: 'PUT',
          json: { ...details(bill), active: !bill.active },
        },
        context,
      )
      await load()
      notice.value = bill.active ? '周期账单已暂停。' : '周期账单已恢复。'
    })
  } catch (failure) {
    error.value = readable(failure)
  }
}

function openPayment(bill: RecurringBill) {
  const currentDay = dateKey()
  paidDate.value = bill.due_date && bill.due_date < currentDay ? bill.due_date : currentDay
  paidAmount.value = bill.amount
  payError.value = ''
  paying.value = bill
}

async function confirm() {
  const bill = paying.value
  if (!bill?.due_date) return
  payError.value = ''
  notice.value = ''
  try {
    await mutate(async (context) => {
      const outcome = await bookRequest<{ created: boolean }>(
        '/recurring-bills/' + bill.id + '/entries/' + bill.due_date,
        {
          method: 'POST',
          json: { paid_date: paidDate.value, amount: paidAmount.value },
        },
        context,
      )
      paying.value = null
      await Promise.all([load(), refresh()])
      notice.value = outcome.created ? '实扣金额已记为一笔支出。' : '这期已入账。'
    })
  } catch (failure) {
    if (paying.value) payError.value = readable(failure)
    else error.value = readable(failure)
  }
}
</script>

<template>
  <section>
    <article class="panel recurring-summary">
      <div class="panel-heading">
        <div class="month-controls">
          <button
            type="button"
            class="secondary icon-button"
            aria-label="上个月"
            :disabled="ledger.writing"
            @click="shiftMonth(-1)"
          >
            ‹
          </button>
          <label class="month-input"
            >账单月份
            <input
              type="month"
              :value="month"
              :disabled="ledger.writing"
              @change="chooseMonthInput"
            />
          </label>
          <button
            type="button"
            class="secondary icon-button"
            aria-label="下个月"
            :disabled="ledger.writing"
            @click="shiftMonth(1)"
          >
            ›
          </button>
        </div>
        <button type="button" :disabled="ledger.writing || ledger.loading" @click="openEditor()">
          添加周期账单
        </button>
      </div>
      <div class="summary-totals">
        <div>
          <span>待确认金额</span><strong>{{ loading ? '—' : pendingTotal }} {{ currency }}</strong>
        </div>
        <div>
          <span>本月账期已入账</span><strong>{{ loading ? '—' : paidTotal }} {{ currency }}</strong>
        </div>
      </div>
      <p class="hint recurring-note">按月查看扣费计划，实际扣款后确认入账。</p>
    </article>
    <AlertMessage :message="error" />
    <AlertMessage :message="notice" success />
    <p v-if="loading" class="hint" role="status">正在读取周期账单…</p>
    <p v-else-if="!bills.length && !error" class="empty-state">本账本还没有周期账单。</p>
    <div v-else-if="plans.length" class="recurring-grid">
      <article v-for="{ bill, entries } in plans" :key="bill.id" class="panel recurring-bill">
        <div class="recurring-line">
          <span class="entry-icon" aria-hidden="true">{{
            categoryGlyph(categoryById(bill.category_id)?.icon)
          }}</span>
          <div>
            <h2>{{ bill.name }}</h2>
            <p class="hint">
              {{ accountName(bill.account_id) }} · {{ categoryName(bill.category_id) }}
            </p>
            <p class="hint">
              {{
                bill.interval_count === 1
                  ? frequencies[bill.interval_unit]
                  : '每 ' + bill.interval_count + ' ' + units[bill.interval_unit]
              }}
              · 首期 {{ bill.first_due_date }}<span v-if="!bill.active"> · 已暂停</span>
            </p>
          </div>
        </div>
        <ul v-if="entries.length" class="recurring-entries" aria-label="本月扣款期次">
          <li v-for="entry in entries" :key="entry.due_date" class="recurring-entry">
            <div>
              <time :datetime="entry.due_date">{{ entry.due_date }}</time>
              <span class="badge" :data-status="entry.status">{{ labels[entry.status] }}</span>
              <span v-if="entry.status === 'paid' && entry.paid_date" class="subtext"
                >实扣 {{ entry.paid_date }}</span
              >
            </div>
            <div class="recurring-amount">
              <strong
                >{{
                  money(
                    entry.status === 'paid' && entry.paid_amount ? entry.paid_amount : entry.amount,
                  )
                }}
                {{ currency }}</strong
              >
              <button
                v-if="bill.active && (entry.status === 'pending' || entry.status === 'void')"
                type="button"
                :aria-label="(entry.status === 'void' ? '重新入账 ' : '确认入账 ') + entry.due_date"
                :disabled="ledger.writing"
                @click="openPayment(entry)"
              >
                {{ entry.status === 'void' ? '重新入账' : '确认入账' }}
              </button>
            </div>
          </li>
        </ul>
        <p v-else class="hint">
          {{ labels[bill.status] }} · 每期 {{ money(bill.amount) }} {{ currency }}
        </p>
        <div class="recurring-actions">
          <button
            type="button"
            class="text-button"
            :disabled="ledger.writing"
            @click="openEditor(bill)"
          >
            编辑
          </button>
          <button
            type="button"
            class="text-button"
            :disabled="ledger.writing"
            @click="toggle(bill)"
          >
            {{ bill.active ? '暂停' : '恢复' }}
          </button>
        </div>
      </article>
    </div>

    <ModalPanel
      :open="editorOpen"
      :title="editing ? '编辑周期账单' : '添加周期账单'"
      :busy="ledger.writing"
      @close="editorOpen = false"
    >
      <form @submit.prevent="save">
        <fieldset :disabled="ledger.writing">
          <label
            >项目名称<input
              v-model.trim="settings.name"
              name="bill_name"
              required
              maxlength="100"
              placeholder="例如：云盘会员"
          /></label>
          <label v-if="!editing"
            >首期扣款日<input v-model="firstDue" name="first_due_date" type="date" required />
          </label>
          <label>
            重复频率
            <select v-model="frequency" name="frequency" :disabled="editing?.frequency_locked">
              <option v-for="(label, unit) in frequencies" :key="unit" :value="unit">
                {{ label }}
              </option>
              <option value="custom">自定义间隔</option>
            </select>
          </label>
          <div v-if="frequency === 'custom'" class="recurring-frequency">
            <label>
              间隔
              <input
                v-model.number="intervalCount"
                name="interval_count"
                type="number"
                min="1"
                max="999"
                required
                :disabled="editing?.frequency_locked"
              />
            </label>
            <label>
              单位
              <select
                v-model="intervalUnit"
                name="interval_unit"
                :disabled="editing?.frequency_locked"
              >
                <option v-for="(label, unit) in units" :key="unit" :value="unit">
                  {{ label }}
                </option>
              </select>
            </label>
          </div>
          <p v-if="editing?.frequency_locked" class="hint">
            此计划已有入账历史。使用新频率时请另建周期账单。
          </p>
          <p
            v-else-if="
              ['month', 'year'].includes(frequency === 'custom' ? intervalUnit : frequency)
            "
            class="hint"
          >
            按首期的日期安排，遇到当月没有对应日期时安排在月末。
          </p>
          <label
            >每期金额<input
              v-model.trim="settings.amount"
              name="bill_amount"
              required
              maxlength="15"
              inputmode="decimal"
          /></label>
          <label>扣款账户<AccountSelect v-model="settings.account_id" name="account_id" /></label>
          <label
            >支出分类
            <select v-model="settings.category_id" name="category_id" required>
              <option value="">请选择分类</option>
              <option v-for="category in expenseCategories" :key="category.id" :value="category.id">
                {{ categoryGlyph(category.icon) }} {{ category.name }}
              </option>
            </select>
          </label>
          <p v-if="!ledger.accounts.length || !expenseCategories.length" class="hint">
            请先添加资金账户和支出分类。
          </p>
          <AlertMessage :message="editorError" />
          <button type="submit" :disabled="!ledger.accounts.length || !expenseCategories.length">
            保存周期账单
          </button>
        </fieldset>
      </form>
    </ModalPanel>
    <ModalPanel
      :open="!!paying"
      :title="'确认入账 · ' + (paying?.name ?? '')"
      :busy="ledger.writing"
      @close="paying = null"
    >
      <form @submit.prevent="confirm">
        <fieldset :disabled="ledger.writing">
          <p class="hint">
            计划扣款 {{ paying?.due_date }} · {{ accountName(paying?.account_id ?? null) }}
          </p>
          <label
            >实扣日期<input
              v-model="paidDate"
              name="paid_date"
              type="date"
              :max="dateKey()"
              required
          /></label>
          <label
            >实扣金额<input
              v-model.trim="paidAmount"
              name="paid_amount"
              inputmode="decimal"
              maxlength="15"
              required
          /></label>
          <AlertMessage :message="payError" />
          <button type="submit">记为支出</button>
        </fieldset>
      </form>
    </ModalPanel>
  </section>
</template>
