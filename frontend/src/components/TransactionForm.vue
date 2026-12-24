<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ledger,
  bookRequest,
  accountById,
  currentBook,
  mutate,
  refresh,
} from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { kindNames, type Kind, type Transaction, type TransactionInput } from '../types'
import { categoryGlyph } from '../utils/category-icons'
import { dateKey, timeKey } from '../utils/finance'
import AlertMessage from './AlertMessage.vue'
import AccountSelect from './AccountSelect.vue'
const props = defineProps<{
  quick?: boolean
  initialDate?: string
}>()
const emit = defineEmits<{ saved: []; finish: [] }>()
const kinds = (Object.entries(kindNames) as [Kind, string][]).filter(([kind]) => kind !== 'refund')
const initialDay = props.initialDate ?? dateKey()
const kind = ref<Kind>('expense'),
  date = ref(initialDay),
  occurredTime = ref(initialDay === dateKey() ? timeKey() : ''),
  timeTouched = ref(false),
  amount = ref(''),
  source = ref(''),
  destination = ref(''),
  category = ref(''),
  memo = ref(''),
  error = ref(''),
  notice = ref('')
const pairedAccounts = computed(() => kind.value === 'transfer' || kind.value === 'repayment')
const needSource = computed(() => kind.value === 'expense' || pairedAccounts.value)
const needCategory = computed(() => ['expense', 'income'].includes(kind.value))
watch(kind, (next) => {
  category.value = ''
  error.value = ''
  notice.value = ''
  if (
    next === 'repayment' &&
    destination.value &&
    accountById(destination.value)?.type !== 'credit'
  )
    destination.value = ''
})
watch(
  () => props.initialDate,
  (next) => {
    if (next) {
      date.value = next
      timeTouched.value = false
      occurredTime.value = next === dateKey() ? timeKey() : ''
    }
  },
)
watch(date, (next) => {
  if (timeTouched.value) return
  occurredTime.value = next === dateKey() ? timeKey() : ''
})
const availableCategories = computed(() =>
  ledger.categories.filter((item) => item.kind === kind.value),
)
function pressAmount(value: string) {
  if (value === '⌫') {
    amount.value = amount.value.slice(0, -1)
    return
  }
  let candidate: string
  if (value === '.' && !amount.value) candidate = '0.'
  else if (amount.value === '0' && value !== '.') candidate = value
  else candidate = amount.value + value
  if (/^(?:0|[1-9][0-9]{0,11})?(?:\.[0-9]{0,2})?$/.test(candidate)) amount.value = candidate
}
async function submit(event: Event) {
  const finish = (event as SubmitEvent).submitter?.getAttribute('data-finish') === 'true'
  error.value = ''
  notice.value = ''
  const payload: TransactionInput = {
    kind: kind.value,
    date: date.value,
    amount: amount.value.trim(),
    memo: memo.value,
  }
  if (occurredTime.value) payload.occurred_time = occurredTime.value
  const sourceAccount = accountById(source.value)
  const destinationAccount = accountById(destination.value)
  if (needSource.value && sourceAccount) payload.source_account_id = sourceAccount.shared_account_id
  if (kind.value !== 'expense' && destinationAccount)
    payload.destination_account_id = destinationAccount.shared_account_id
  if (needCategory.value) payload.category_id = category.value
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
      timeTouched.value = false
      occurredTime.value = date.value === dateKey() ? timeKey() : ''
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
  <article
    class="panel"
    id="record-panel"
    :class="{ 'quick-record-panel': quick }"
    :data-kind="kind"
  >
    <div class="panel-heading">
      <h2>{{ quick ? '交易详情' : '记一笔' }}</h2>
      <RouterLink v-if="quick" to="/transactions" class="quiet-link">
        查看流水 <span aria-hidden="true">↗</span>
      </RouterLink>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <form id="transaction-form" @submit.prevent="submit">
      <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
        <div v-if="quick" class="record-kinds wide" role="group" aria-label="交易类型">
          <button
            v-for="[value, label] in kinds"
            :key="value"
            type="button"
            :aria-pressed="value === kind"
            @click="kind = value"
          >
            {{ label }}
          </button>
        </div>
        <label v-else
          >交易类型<select v-model="kind" name="kind">
            <option v-for="[value, label] in kinds" :key="value" :value="value">
              {{ label }}
            </option>
          </select></label
        ><label>发生日期<input v-model="date" name="date" type="date" required /></label
        ><label
          >发生时间（选填）<input
            v-model="occurredTime"
            name="occurred_time"
            type="time"
            @input="timeTouched = true" /></label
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
            :disabled="needCategory && !availableCategories.length"
          >
            保存并再记
          </button>
          <button
            type="submit"
            :data-finish="quick ? 'true' : undefined"
            :disabled="quick && needCategory && !availableCategories.length"
          >
            {{ ledger.writing ? '处理中…' : quick ? '保存并完成' : '保存流水' }}
          </button>
        </div>
      </fieldset>
    </form>
  </article>
</template>
