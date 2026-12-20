<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { accountName, categoryById, categoryName, currentBook } from '../composables/ledger'
import { kindNames, type Transaction } from '../types'
import { money } from '../utils/finance'
import { categoryGlyph } from '../utils/category-icons'
import TransactionEditor from './TransactionEditor.vue'

const props = defineProps<{ rows: Transaction[]; grouped?: boolean; detailed?: boolean }>()
defineEmits<{ changed: [] }>()
const selected = ref('')
let trigger: HTMLButtonElement | undefined
function open(row: Transaction, event: MouseEvent) {
  trigger = event.currentTarget as HTMLButtonElement
  selected.value = row.id
}
async function close() {
  selected.value = ''
  await nextTick()
  if (trigger?.isConnected) trigger.focus()
}
function amountKind(row: Transaction) {
  if (row.kind === 'refund' && row.refund_original_kind === 'income') return 'expense'
  return row.kind
}
function amountSign(row: Transaction) {
  const kind = amountKind(row)
  if (kind === 'expense') return '−'
  return kind === 'income' || kind === 'refund' ? '+' : ''
}
function kindLabel(row: Transaction) {
  if (row.kind === 'refund' && row.refund_original_kind === 'income') return '收入退回'
  return kindNames[row.kind]
}
const groups = computed(() => {
  const dates = new Map<string, Transaction[]>()
  for (const row of props.rows) {
    const key = props.grouped ? row.date : ''
    if (!dates.has(key)) dates.set(key, [])
    dates.get(key)?.push(row)
  }
  return dates
})
const glyphs = { income: '↙', expense: '↗', transfer: '↔', repayment: '↶', refund: '↩' }
function accountLabel(row: Transaction) {
  const names = []
  if (row.source_account_id)
    names.push(accountName(row.source_account_id, row.source_account_archived_name))
  if (row.destination_account_id)
    names.push(accountName(row.destination_account_id, row.destination_account_archived_name))
  return names.length ? names.join(' → ') : '未选账户'
}
</script>

<template>
  <div class="entry-list" :class="{ 'entry-register': detailed }" id="transaction-rows">
    <div v-if="detailed && rows.length" class="entry-columns" aria-hidden="true">
      <span>分类</span><span>账户</span><span>备注</span><span>金额</span>
    </div>
    <section v-for="[date, entries] in groups" :key="date" class="entry-group">
      <h3 v-if="date" class="entry-date">
        <time :datetime="date">{{ date }}</time>
      </h3>
      <ul>
        <li v-for="row in entries" :key="row.id">
          <button
            type="button"
            class="entry-row"
            :class="{ voided: row.status === 'void' }"
            aria-haspopup="dialog"
            @click="open(row, $event)"
          >
            <span class="entry-icon" :data-kind="amountKind(row)" aria-hidden="true">{{
              row.category_id
                ? categoryGlyph(categoryById(row.category_id)?.icon)
                : glyphs[row.kind]
            }}</span>
            <span class="entry-description">
              <strong>{{
                row.category_id ? categoryName(row.category_id) : kindLabel(row)
              }}</strong>
              <span v-if="row.occurred_time" class="entry-time">{{ row.occurred_time }}</span>
              <span v-if="row.status === 'void'" class="entry-status">已作废</span>
            </span>
            <span class="entry-account subtext">{{ accountLabel(row) }}</span>
            <span v-if="row.memo || row.void_reason" class="entry-memo subtext">
              {{ row.memo }}<template v-if="row.memo && row.void_reason"> · </template
              >{{ row.void_reason }}
            </span>
            <span class="entry-amount">
              <strong :data-kind="amountKind(row)"
                >{{ amountSign(row) }}{{ money(row.amount) }}</strong
              >
              <span class="subtext">{{ currentBook()?.currency }} · {{ kindLabel(row) }}</span>
            </span>
          </button>
        </li>
      </ul>
    </section>
    <p v-if="!rows.length" class="table-empty">暂无符合条件的流水</p>
    <TransactionEditor
      v-if="selected"
      :key="selected"
      :id="selected"
      @close="close"
      @changed="$emit('changed')"
    />
  </div>
</template>
