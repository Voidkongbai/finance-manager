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
  currentBook,
  ledger,
  mutate,
  refresh,
} from '../composables/ledger'
import type { RecurringBill, RecurringBillSettings } from '../types'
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
const labels = {
  paid: '已入账',
  pending: '待确认',
  paused: '已暂停',
  void: '流水已作废',
  not_started: '未开始',
}

function sum(mode: 'pending' | 'paid') {
  let total = 0n
  for (const bill of bills.value) {
    if (mode === 'paid' && bill.status === 'paid' && bill.paid_amount)
      total += cents(bill.paid_amount)
    if (mode === 'pending' && ['pending', 'void'].includes(bill.status)) total += cents(bill.amount)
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
  editorError.value = ''
  editorOpen.value = true
}

async function save() {
  editorError.value = ''
  notice.value = ''
  const bill = editing.value
  try {
    await mutate(async (context) => {
      if (bill) {
        await bookRequest(
          '/recurring-bills/' + bill.id,
          {
            method: 'PUT',
            json: { ...settings.value, active: bill.active },
          },
          context,
        )
      } else {
        const payload = { ...settings.value, first_due_date: firstDue.value }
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
  paidDate.value = bill.due_date && bill.due_date < today ? bill.due_date : today
  paidAmount.value = bill.amount
  payError.value = ''
  paying.value = bill
}

async function confirm() {
  const bill = paying.value
  if (!bill) return
  payError.value = ''
  notice.value = ''
  try {
    await mutate(async (context) => {
      const outcome = await bookRequest<{ created: boolean }>(
        '/recurring-bills/' + bill.id + '/entries/' + month.value,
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
              @change="setMonth(($event.target as HTMLInputElement).value)"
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
          <span>本期已入账</span><strong>{{ loading ? '—' : paidTotal }} {{ currency }}</strong>
        </div>
      </div>
      <p class="hint recurring-note">按月查看扣费计划，实际扣款后确认入账。</p>
    </article>
    <AlertMessage :message="error" />
    <AlertMessage :message="notice" success />
    <p v-if="loading" class="hint" role="status">正在读取周期账单…</p>
    <p v-else-if="!bills.length && !error" class="panel hint">本账本还没有周期账单。</p>
    <article v-for="bill in bills" :key="bill.id" class="panel recurring-bill">
      <div class="recurring-line">
        <span class="entry-icon" aria-hidden="true">{{
          categoryGlyph(categoryById(bill.category_id)?.icon)
        }}</span>
        <div>
          <h2>{{ bill.name }}</h2>
          <p class="hint">
            {{ accountName(bill.account_id) }} · {{ categoryById(bill.category_id)?.name }}
          </p>
          <p class="hint">
            {{ bill.due_date ? '计划扣款 ' + bill.due_date : '首期扣款 ' + bill.first_due_date }}
          </p>
        </div>
        <div class="recurring-amount">
          <strong
            >{{ money(bill.status === 'paid' ? (bill.paid_amount ?? bill.amount) : bill.amount) }}
            {{ currency }}</strong
          >
          <span class="subtext">{{ labels[bill.status] }}</span>
          <time
            v-if="bill.status === 'paid'"
            class="subtext"
            :datetime="bill.paid_date ?? undefined"
            >{{ bill.paid_date }}</time
          >
        </div>
      </div>
      <div class="recurring-actions">
        <button
          type="button"
          class="text-button"
          :disabled="ledger.writing"
          @click="openEditor(bill)"
        >
          编辑
        </button>
        <button type="button" class="text-button" :disabled="ledger.writing" @click="toggle(bill)">
          {{ bill.active ? '暂停' : '恢复' }}
        </button>
        <button
          v-if="bill.status === 'pending' || bill.status === 'void'"
          type="button"
          :disabled="ledger.writing"
          @click="openPayment(bill)"
        >
          {{ bill.status === 'void' ? '重新入账' : '确认入账' }}
        </button>
      </div>
    </article>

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
            <small>以后每月同日，短月按月末。</small>
          </label>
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
          <p class="hint">账期 {{ month }} · {{ accountName(paying?.account_id ?? null) }}</p>
          <label
            >实扣日期<input v-model="paidDate" name="paid_date" type="date" :max="today" required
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
