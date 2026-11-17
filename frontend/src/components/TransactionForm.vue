<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ledger,
  bookRequest,
  accountName,
  categoryName,
  currentBook,
  mutate,
  refresh,
} from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { kindNames, type Kind, type Page, type Transaction, type TransactionInput } from '../types'
import AlertMessage from './AlertMessage.vue'
import AccountSelect from './AccountSelect.vue'
const props = defineProps<{ refundTarget?: Transaction | null }>()
const emit = defineEmits<{ saved: [] }>()
const localDate = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const kind = ref<Kind>('expense'),
  date = ref(localDate()),
  amount = ref(''),
  source = ref(''),
  destination = ref(''),
  category = ref(''),
  refund = ref(''),
  memo = ref(''),
  error = ref(''),
  notice = ref(''),
  expenses = ref<Transaction[]>([]),
  loadingRefunds = ref(false)
const needSource = computed(() => ['expense', 'transfer', 'repayment'].includes(kind.value))
const needCategory = computed(() => ['expense', 'income'].includes(kind.value))
const original = computed(() => expenses.value.find((t) => t.id === refund.value))
let refundVersion = 0
async function loadExpenses(selected = '') {
  const mine = ++refundVersion
  loadingRefunds.value = true
  try {
    let rows: Transaction[] = [],
      offset = 0,
      total = 1
    while (offset < total) {
      const data = await bookRequest<Page<Transaction>>(
        `/transactions?kind=expense&status=active&limit=200&offset=${offset}`,
      )
      rows = rows.concat(data.items)
      total = data.total
      offset += 200
    }
    if (mine !== refundVersion) return
    expenses.value = rows
    refund.value = selected
  } catch (e) {
    error.value = readable(e)
  } finally {
    if (mine === refundVersion) loadingRefunds.value = false
  }
}
watch(kind, async (value) => {
  category.value = ''
  if (value === 'refund') await loadExpenses(props.refundTarget?.id ?? '')
})
watch(
  () => props.refundTarget,
  async (value) => {
    if (!value) return
    amount.value = ''
    memo.value = ''
    destination.value = value.source_account_id ?? ''
    date.value = localDate()
    if (kind.value !== 'refund') kind.value = 'refund'
    else await loadExpenses(value.id)
  },
)
async function submit() {
  error.value = ''
  notice.value = ''
  const payload: TransactionInput = {
    kind: kind.value,
    date: date.value,
    amount: amount.value,
    memo: memo.value,
  }
  if (needSource.value) payload.source_account_id = source.value
  if (kind.value !== 'expense') payload.destination_account_id = destination.value
  if (needCategory.value) payload.category_id = category.value
  if (kind.value === 'refund') payload.refund_of_id = refund.value
  try {
    await mutate(async (c) => {
      const pending = reserve(c.id, 'transaction', payload)
      const result = await bookRequest<{ created: boolean; item: Transaction }>(
        '/transactions',
        { method: 'POST', json: { ...payload, external_key: pending.key } },
        c,
      )
      pending.confirm()
      amount.value = ''
      memo.value = ''
      await refresh()
      notice.value = result.created
        ? '流水已保存，余额与统计已更新。'
        : '已确认同一流水，不会重复记账。'
      emit('saved')
    })
  } catch (e) {
    error.value = readable(e)
  }
}
</script>
<template>
  <article class="panel" id="record-panel">
    <div class="panel-heading">
      <h2>记一笔</h2>
      <span class="badge">金额精确到分</span>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <form id="transaction-form" @submit.prevent="submit">
      <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
        <label
          >交易类型<select v-model="kind" name="kind">
            <option v-for="(label, value) in kindNames" :key="value" :value="value">
              {{ label }}
            </option>
          </select></label
        ><label>发生日期<input v-model="date" name="date" type="date" required /></label
        ><label
          >金额 {{ currentBook()?.currency
          }}<input
            v-model="amount"
            name="amount"
            type="text"
            inputmode="decimal"
            required
            maxlength="15"
            placeholder="0.00"
          /><small>填写正数，最多两位小数</small></label
        ><label v-if="needSource"
          >转出账户<AccountSelect v-model="source" name="source_account_id" /></label
        ><label v-if="kind !== 'expense'"
          >转入账户<AccountSelect
            v-model="destination"
            name="destination_account_id"
            :credit-only="kind === 'repayment'" /></label
        ><label v-if="needCategory"
          >收支分类<select v-model="category" name="category_id" required>
            <option value="">请选择分类</option>
            <option
              v-for="c in ledger.categories.filter((c) => c.kind === kind)"
              :key="c.id"
              :value="c.id"
            >
              {{ c.name }}
            </option>
          </select></label
        ><label v-if="kind === 'refund'" class="wide"
          >原始支出<select v-model="refund" name="refund_of_id" required :disabled="loadingRefunds">
            <option value="">{{ loadingRefunds ? '加载中…' : '请选择原支出' }}</option>
            <option v-for="item in expenses" :key="item.id" :value="item.id">
              {{ item.date }} · {{ accountName(item.source_account_id) }} · {{ item.amount }} ·
              {{ item.memo.slice(0, 35) }}
            </option></select
          ><small
            >{{
              original
                ? `原金额 ${original.amount}；分类 ${categoryName(original.category_id)}。`
                : '选择有效原始支出。'
            }}累计退款不可超过原金额。</small
          ></label
        ><label class="wide"
          >备注（选填）<input
            v-model="memo"
            name="memo"
            maxlength="1000"
            placeholder="这笔款项的用途"
        /></label>
        <div class="form-footer wide">
          <p class="hint">转账与还款不计收支；手续费另记支出。</p>
          <button :disabled="loadingRefunds">{{ ledger.writing ? '处理中…' : '保存流水' }}</button>
        </div>
      </fieldset>
    </form>
  </article>
</template>
