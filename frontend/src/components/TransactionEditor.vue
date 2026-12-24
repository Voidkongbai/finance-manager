<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { readable } from '../api/client'
import { reserve } from '../api/idempotency'
import {
  accountById,
  accountName,
  bookRequest,
  categoryName,
  currentBook,
  ledger,
  mutate,
  refresh,
} from '../composables/ledger'
import { kindNames, type TransactionDetail, type TransactionInput } from '../types'
import { categoryGlyph } from '../utils/category-icons'
import { cents, dateKey, money, timeKey } from '../utils/finance'
import AccountSelect from './AccountSelect.vue'
import AlertMessage from './AlertMessage.vue'
import ModalPanel from './ModalPanel.vue'

const props = defineProps<{ id: string }>()
const emit = defineEmits<{ close: []; changed: [] }>()
const row = ref<TransactionDetail>()
const mode = ref<'edit' | 'refund' | 'void'>('edit')
const loading = ref(true)
const error = ref('')
const notice = ref('')
const date = ref('')
const occurredTime = ref('')
const refundTimeTouched = ref(false)
const amount = ref('')
const memo = ref('')
const category = ref('')
const source = ref('')
const destination = ref('')
const refundAccount = ref('')
const reason = ref('')
const confirmed = ref(false)
const endpoint = '/transactions/' + encodeURIComponent(props.id)
const paired = computed(() => row.value?.kind === 'transfer' || row.value?.kind === 'repayment')
const incomeRefund = computed(() => row.value?.refund_original_kind === 'income')
const allowRefund = computed(() => cents(row.value?.refundable_amount ?? '0') > 0n)
const refundIsOutflow = computed(() => row.value?.kind === 'income')
const originalAccount = computed(() =>
  refundIsOutflow.value ? row.value?.destination_account_id : row.value?.source_account_id,
)
const originalArchived = computed(() =>
  refundIsOutflow.value
    ? row.value?.destination_account_archived_name
    : row.value?.source_account_archived_name,
)
const categories = computed(() => ledger.categories.filter((item) => item.kind === row.value?.kind))
const title = computed(() => {
  if (mode.value === 'refund') return refundIsOutflow.value ? '退回收入' : '支出退款'
  if (mode.value === 'void') return '作废流水'
  return row.value?.status === 'void' ? '流水详情' : '编辑流水'
})

function populate(item: TransactionDetail) {
  row.value = item
  date.value = item.date
  occurredTime.value = item.occurred_time ?? ''
  amount.value = item.amount
  memo.value = item.memo
  category.value = item.category_id ?? ''
  source.value = item.source_account_id ?? ''
  destination.value = item.destination_account_id ?? ''
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    populate(await bookRequest<TransactionDetail>(endpoint))
  } catch (e) {
    error.value = readable(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

function changeMode(value: typeof mode.value) {
  if (!row.value) return
  error.value = ''
  notice.value = ''
  populate(row.value)
  mode.value = value
  if (value === 'refund') {
    const today = dateKey()
    date.value = today < row.value.date ? row.value.date : today
    refundTimeTouched.value = false
    occurredTime.value = date.value === today ? timeKey() : ''
    amount.value = row.value.refundable_amount ?? ''
    refundAccount.value = accountById(originalAccount.value ?? null)?.shared_account_id ?? ''
    memo.value = ''
  }
  if (value === 'void') {
    reason.value = ''
    confirmed.value = false
  }
}

watch(date, (next) => {
  if (mode.value !== 'refund' || refundTimeTouched.value) return
  occurredTime.value = next === dateKey() ? timeKey() : ''
})

async function saveEdit() {
  if (!row.value) return
  const payload = {
    revision: row.value.revision,
    date: date.value,
    occurred_time: occurredTime.value || null,
    amount: amount.value.trim(),
    memo: memo.value,
    category_id: categories.value.length ? category.value : null,
    source_account_id: source.value || null,
    destination_account_id: destination.value || null,
  }
  await save(async (scope) => {
    populate(
      await bookRequest<TransactionDetail>(endpoint, { method: 'PUT', json: payload }, scope),
    )
    notice.value = '流水已更新。'
  })
}

async function saveRefund() {
  if (!row.value) return
  const payload: TransactionInput = {
    kind: 'refund',
    date: date.value,
    amount: amount.value.trim(),
    memo: memo.value,
    refund_of_id: row.value.id,
  }
  if (occurredTime.value) payload.occurred_time = occurredTime.value
  if (refundAccount.value) {
    if (refundIsOutflow.value) payload.source_account_id = refundAccount.value
    else payload.destination_account_id = refundAccount.value
  }
  await save(async (scope) => {
    const pending = reserve(scope.id, 'transaction', payload)
    await bookRequest(
      '/transactions',
      { method: 'POST', json: { ...payload, external_key: pending.key } },
      scope,
    )
    pending.confirm()
    mode.value = 'edit'
    row.value = undefined
    await load()
    notice.value = '退款已入账。'
  })
}

async function saveVoid() {
  if (!confirmed.value) return
  await save(async (scope) => {
    await bookRequest(
      endpoint + '/void',
      { method: 'POST', json: { reason: reason.value.trim() } },
      scope,
    )
    mode.value = 'edit'
    row.value = undefined
    await load()
    notice.value = '流水已作废。'
  })
}

async function save(action: Parameters<typeof mutate>[0]) {
  error.value = ''
  notice.value = ''
  try {
    await mutate(async (scope) => {
      await action(scope)
      await refresh()
      emit('changed')
    })
  } catch (e) {
    error.value = readable(e)
  }
}
</script>

<template>
  <ModalPanel
    class="transaction-editor"
    :open="true"
    :title="title"
    :busy="ledger.writing"
    @close="emit('close')"
  >
    <AlertMessage :message="notice" success />
    <AlertMessage :message="error" />
    <p v-if="loading" class="hint" role="status">正在读取流水…</p>
    <button v-else-if="!row" type="button" class="secondary" @click="load">重新读取</button>
    <template v-else>
      <p class="hint transaction-summary">
        {{ row.kind === 'refund' ? (incomeRefund ? '收入退回' : '支出退款') : kindNames[row.kind] }}
        · {{ row.occurred_time ? `${row.date} ${row.occurred_time}` : row.date }} ·
        {{ money(row.amount) }} {{ currentBook()?.currency }}
      </p>
      <dl v-if="row.status === 'void'" class="transaction-details">
        <dt>分类</dt>
        <dd>{{ categoryName(row.category_id) }}</dd>
        <dt v-if="row.source_account_id">转出账户</dt>
        <dd v-if="row.source_account_id">
          {{ accountName(row.source_account_id, row.source_account_archived_name) }}
        </dd>
        <dt v-if="row.destination_account_id">转入账户</dt>
        <dd v-if="row.destination_account_id">
          {{ accountName(row.destination_account_id, row.destination_account_archived_name) }}
        </dd>
        <dt>备注</dt>
        <dd>{{ row.memo || '—' }}</dd>
        <dt>作废原因</dt>
        <dd>{{ row.void_reason }}</dd>
      </dl>
      <template v-else-if="mode === 'edit'">
        <form id="transaction-edit-form" @submit.prevent="saveEdit">
          <fieldset class="form-grid" :disabled="ledger.writing">
            <label>发生日期<input v-model="date" name="date" type="date" required /></label>
            <label
              >发生时间（选填）<input v-model="occurredTime" name="occurred_time" type="time"
            /></label>
            <label
              >金额<input
                v-model="amount"
                name="amount"
                type="text"
                inputmode="decimal"
                maxlength="15"
                required
            /></label>
            <label v-if="paired || row.kind === 'expense' || incomeRefund">
              {{ paired ? '转出账户' : '付款账户（选填）' }}
              <AccountSelect
                v-model="source"
                name="source_account_id"
                :optional="!paired"
                :archived-name="row.source_account_archived_name"
                :archived-id="row.source_account_id"
              />
            </label>
            <label
              v-if="paired || row.kind === 'income' || (row.kind === 'refund' && !incomeRefund)"
            >
              {{ paired ? '转入账户' : '收款账户（选填）' }}
              <AccountSelect
                v-model="destination"
                name="destination_account_id"
                :optional="!paired"
                :credit-only="row.kind === 'repayment'"
                :archived-name="row.destination_account_archived_name"
                :archived-id="row.destination_account_id"
              />
            </label>
            <label v-if="row.kind === 'income' || row.kind === 'expense'"
              >收支分类
              <select v-model="category" name="category_id" required>
                <option v-for="item in categories" :key="item.id" :value="item.id">
                  {{ categoryGlyph(item.icon) }} {{ item.name }}
                </option>
              </select>
            </label>
            <p v-if="row.kind === 'refund'" class="hint wide">
              分类随原流水 · {{ categoryName(row.category_id) }}
            </p>
            <label class="wide"
              >备注（选填）<input v-model="memo" name="memo" maxlength="1000"
            /></label>
            <div class="form-footer wide">
              <button type="button" class="text-button danger-text" @click="changeMode('void')">
                作废流水
              </button>
              <button type="submit">保存修改</button>
            </div>
          </fieldset>
        </form>
        <section v-if="row.refunded_amount !== undefined" class="transaction-refund">
          <div class="transaction-refund-heading">
            <h3>退款</h3>
            <button
              v-if="allowRefund"
              type="button"
              class="secondary"
              :disabled="ledger.writing"
              @click="changeMode('refund')"
            >
              {{ refundIsOutflow ? '退回收入' : '发起退款' }}
            </button>
          </div>
          <dl>
            <div>
              <dt>原金额</dt>
              <dd>{{ money(row.amount) }}</dd>
            </div>
            <div>
              <dt>已退</dt>
              <dd>{{ money(row.refunded_amount) }}</dd>
            </div>
            <div>
              <dt>可退</dt>
              <dd>
                <strong>{{ money(row.refundable_amount ?? '0') }}</strong>
              </dd>
            </div>
          </dl>
          <small v-if="row.refunded_amount !== '0.00'"
            >原金额须覆盖已退金额，发生日期须在首次有效退款当日或之前。</small
          >
        </section>
      </template>
      <form v-else-if="mode === 'refund'" id="refund-form" @submit.prevent="saveRefund">
        <fieldset class="form-grid" :disabled="ledger.writing">
          <p class="wide">
            {{ refundIsOutflow ? '资金流出，按退款日冲减收入' : '资金流入，按退款日冲减支出' }}
            · {{ categoryName(row.category_id) }}
          </p>
          <label
            >退款日期<input v-model="date" name="date" type="date" :min="row.date" required
          /></label>
          <label
            >退款时间（选填）<input
              v-model="occurredTime"
              name="occurred_time"
              type="time"
              @input="refundTimeTouched = true"
          /></label>
          <label
            >退款金额<input
              v-model="amount"
              name="amount"
              type="text"
              inputmode="decimal"
              maxlength="15"
              required
            />
            <small>截至当前可退 {{ money(row.refundable_amount ?? '0') }}</small>
          </label>
          <label>
            {{ refundIsOutflow ? '退款付款账户（选填）' : '退款收款账户（选填）' }}
            <AccountSelect
              v-model="refundAccount"
              :name="refundIsOutflow ? 'source_account_id' : 'destination_account_id'"
              optional
            />
            <small v-if="originalArchived">原账户已停用，可选择其他账户或留空。</small>
          </label>
          <label class="wide"
            >备注（选填）<input v-model="memo" name="memo" maxlength="1000"
          /></label>
          <div class="form-footer wide">
            <button type="submit">{{ refundIsOutflow ? '确认退回收入' : '确认支出退款' }}</button>
            <button type="button" class="text-button" @click="changeMode('edit')">返回编辑</button>
          </div>
        </fieldset>
      </form>
      <form v-else id="void-form" @submit.prevent="saveVoid">
        <fieldset :disabled="ledger.writing">
          <label
            >作废原因<textarea
              v-model.trim="reason"
              name="reason"
              required
              maxlength="500"
              rows="3"
            ></textarea>
          </label>
          <label class="checkbox-label"
            ><input
              v-model="confirmed"
              name="confirm"
              type="checkbox"
              required
            />我确认作废，余额与统计将重新计算，原记录会保留。</label
          >
          <div class="form-footer">
            <button type="submit" class="danger">确认作废</button>
            <button type="button" class="text-button" @click="changeMode('edit')">返回编辑</button>
          </div>
        </fieldset>
      </form>
    </template>
  </ModalPanel>
</template>
