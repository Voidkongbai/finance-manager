<script setup lang="ts">
import { computed } from 'vue'
import { accountName, categoryById, categoryName, currentBook } from '../composables/ledger'
import { kindNames, type Transaction } from '../types'
import { money } from '../utils/finance'
import { categoryGlyph } from '../utils/category-icons'

const props = defineProps<{ rows: Transaction[]; grouped?: boolean; actions?: boolean }>()
defineEmits<{ refund: [row: Transaction]; void: [row: Transaction] }>()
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
  <div class="entry-list" id="transaction-rows">
    <section v-for="[date, entries] in groups" :key="date" class="entry-group">
      <h3 v-if="date" class="entry-date">
        <time :datetime="date">{{ date }}</time>
      </h3>
      <ul>
        <li
          v-for="row in entries"
          :key="row.id"
          class="entry-row"
          :class="{ voided: row.status === 'void' }"
        >
          <span class="entry-icon" :data-kind="row.kind" aria-hidden="true">{{
            row.category_id ? categoryGlyph(categoryById(row.category_id)?.icon) : glyphs[row.kind]
          }}</span>
          <div class="entry-description">
            <strong>{{
              row.category_id ? categoryName(row.category_id) : kindNames[row.kind]
            }}</strong>
            <span class="subtext"
              >{{ accountLabel(row) }}<template v-if="row.memo"> · {{ row.memo }}</template></span
            >
            <span v-if="row.status === 'void'" class="subtext">已作废 · {{ row.void_reason }}</span>
          </div>
          <div class="entry-amount">
            <strong :data-kind="row.kind"
              >{{ row.kind === 'expense' ? '−' : ['income', 'refund'].includes(row.kind) ? '+' : ''
              }}{{ money(row.amount) }}</strong
            >
            <span class="subtext">{{ currentBook()?.currency }} · {{ kindNames[row.kind] }}</span>
            <div v-if="actions && row.status === 'active'" class="row-actions">
              <button
                v-if="row.kind === 'expense'"
                class="text-button"
                type="button"
                @click="$emit('refund', row)"
              >
                退款
              </button>
              <button class="text-button" type="button" @click="$emit('void', row)">作废</button>
            </div>
          </div>
        </li>
      </ul>
    </section>
    <p v-if="!rows.length" class="table-empty">暂无符合条件的流水</p>
  </div>
</template>
