<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ledger,
  bookRequest,
  accountById,
  accountName,
  categoryName,
  currentBook,
  mutate,
  refresh,
} from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { kindNames, type Kind, type Page, type Transaction, type TransactionInput } from '../types'
import { categoryGlyph } from '../utils/category-icons'
import { dateKey } from '../utils/finance'
import AlertMessage from './AlertMessage.vue'
import AccountSelect from './AccountSelect.vue'
const props = defineProps<{
  refundTarget?: Transaction | null
  quick?: boolean
  initialDate?: string
}>()
const emit = defineEmits<{ saved: []; finish: [] }>()
const kinds = Object.entries(kindNames) as [Kind, string][]
const kind = ref<Kind>(props.refundTarget ? 'refund' : 'expense'),
  date = ref(props.initialDate ?? dateKey()),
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
const pairedAccounts = computed(() => kind.value === 'transfer' || kind.value === 'repayment')
const needSource = computed(() => kind.value === 'expense' || pairedAccounts.value)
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
    destination.value = accountById(value.source_account_id)?.shared_account_id ?? ''
    date.value = dateKey()
    if (kind.value !== 'refund') kind.value = 'refund'
    else await loadExpenses(value.id)
  },
  { immediate: true },
)
const availableCategories = computed(() =>
  ledger.categories.filter((item) => item.kind === kind.value),
)
function pressAmount(value: string) {
  if (value === '⌫') {
    amount.value = amount.value.slice(0, -1)
    return
  }
  const candidate = value === '.' && !amount.value ? '0.' : amount.value + value
  if (/^(?:0|[1-9][0-9]{0,11})?(?:\.[0-9]{0,2})?$/.test(candidate)) amount.value = candidate
}
async function submit(event: Event) {
  const finish = (event as SubmitEvent).submitter?.getAttribute('data-finish') === 'true'
  error.value = ''
  notice.value = ''
  const payload: TransactionInput = {
    kind: kind.value,
    date: date.value,
    amount: amount.value,
    memo: memo.value,
  }
  const sourceAccount = accountById(source.value)
  const destinationAccount = accountById(destination.value)
  if (needSource.value && sourceAccount) payload.source_account_id = sourceAccount.shared_account_id
  if (kind.value !== 'expense' && destinationAccount)
    payload.destination_account_id = destinationAccount.shared_account_id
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
    if (finish) emit('finish')
  } catch (e) {
    error.value = readable(e)
  }
}
</script>
<template>
  <article class="panel" id="record-panel" :class="{ 'quick-record-panel': quick }">
    <div class="panel-heading">
      <h2>记一笔</h2>
      <RouterLink v-if="quick" to="/transactions" class="quiet-link">查看流水 ↗</RouterLink>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <form id="transaction-form" @submit.prevent="submit">
      <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
        <div v-if="quick" class="record-kinds wide" aria-label="交易类型">
          <button
            v-for="[value, label] in kinds"
            :key="value"
            type="button"
            class="secondary"
            :aria-pressed="value === kind"
            @click="kind = value"
          >
            {{ label }}
          </button>
        </div>
        <label v-else
          >交易类型<select v-model="kind" name="kind">
            <option v-for="(label, value) in kindNames" :key="value" :value="value">
              {{ label }}
            </option>
          </select></label
        ><label>发生日期<input v-model="date" name="date" type="date" required /></label
        ><label :class="{ 'record-amount wide': quick }"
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
          >{{ pairedAccounts ? '转出账户' : '付款账户（选填）'
          }}<AccountSelect
            v-model="source"
            name="source_account_id"
            :optional="!pairedAccounts" /></label
        ><label v-if="kind !== 'expense'"
          >{{ pairedAccounts ? '转入账户' : '收款账户（选填）'
          }}<AccountSelect
            v-model="destination"
            name="destination_account_id"
            :optional="!pairedAccounts"
            :credit-only="kind === 'repayment'"
        /></label>
        <fieldset v-if="quick && needCategory" class="record-categories wide">
          <legend>收支分类</legend>
          <div class="category-options">
            <label v-for="item in availableCategories" :key="item.id">
              <input
                v-model="category"
                type="radio"
                name="category_choice"
                :value="item.id"
                required
              />
              <span
                ><span aria-hidden="true">{{ categoryGlyph(item.icon) }}</span
                >{{ item.name }}</span
              >
            </label>
          </div>
          <RouterLink v-if="!availableCategories.length" to="/categories" class="quiet-link"
            >先添加{{ kindNames[kind] }}分类 ↗</RouterLink
          >
        </fieldset>
        <label v-else-if="needCategory"
          >收支分类<select v-model="category" name="category_id" required>
            <option value="">请选择分类</option>
            <option
              v-for="c in ledger.categories.filter((c) => c.kind === kind)"
              :key="c.id"
              :value="c.id"
            >
              {{ categoryGlyph(c.icon) }} {{ c.name }}
            </option>
          </select></label
        ><label v-if="kind === 'refund'" class="wide"
          >原始支出<select v-model="refund" name="refund_of_id" required :disabled="loadingRefunds">
            <option value="">{{ loadingRefunds ? '加载中…' : '请选择原支出' }}</option>
            <option v-for="item in expenses" :key="item.id" :value="item.id">
              {{ item.date }} ·
              {{
                item.source_account_id
                  ? accountName(item.source_account_id, item.source_account_archived_name)
                  : '未选账户'
              }}
              · {{ item.amount }} · {{ item.memo.slice(0, 35) }}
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
        <details v-if="quick" class="keypad wide">
          <summary>数字键盘</summary>
          <div class="keypad-grid">
            <button
              v-for="symbol in ['1', '2', '3', '4', '5', '6', '7', '8', '9', '.', '0', '⌫']"
              :key="symbol"
              class="secondary"
              type="button"
              :aria-label="symbol === '⌫' ? '删除一位' : undefined"
              @click="pressAmount(symbol)"
            >
              {{ symbol }}
            </button>
          </div>
        </details>
        <div class="form-footer wide" :class="{ 'quick-actions': quick }">
          <p class="hint">转账与还款不计收支；手续费另记支出。</p>
          <button
            v-if="quick"
            class="secondary"
            type="submit"
            :disabled="loadingRefunds || (needCategory && !availableCategories.length)"
          >
            保存并再记
          </button>
          <button
            type="submit"
            :data-finish="quick ? 'true' : undefined"
            :disabled="loadingRefunds || (quick && needCategory && !availableCategories.length)"
          >
            {{ ledger.writing ? '处理中…' : quick ? '保存并完成' : '保存流水' }}
          </button>
        </div>
      </fieldset>
    </form>
  </article>
</template>
