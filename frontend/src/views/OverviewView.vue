<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ledger } from '../composables/ledger'
import { readable, request } from '../api/client'
import type { CombinedStatistics } from '../types'
import { dateKey } from '../utils/finance'
import AlertMessage from '../components/AlertMessage.vue'
import StatisticsGroup from '../components/StatisticsGroup.vue'

const periods = [
  ['month', '本月'],
  ['year', '本年'],
  ['custom', '自定义'],
  ['all', '全部日期'],
] as const
type Period = (typeof periods)[number][0]

const selected = ref(ledger.id ? [ledger.id] : [])
const period = ref<Period>('all')
const start = ref('')
const end = ref('')
const error = ref('')
const busy = ref(false)
const applied = ref<{ signature: string; range: string; statistics: CombinedStatistics } | null>(
  null,
)
const controller = new AbortController()

const signature = computed(() =>
  JSON.stringify([
    selected.value.slice().sort(),
    period.value,
    ...(period.value === 'custom' ? [start.value, end.value] : []),
  ]),
)
const allSelected = computed(() => selected.value.length === ledger.books.length)

function dateRange() {
  if (period.value === 'all') return ['', '']
  if (period.value === 'custom') return [start.value, end.value]

  const today = new Date()
  const year = today.getFullYear()
  const month = today.getMonth()
  return period.value === 'month'
    ? [dateKey(new Date(year, month, 1)), dateKey(new Date(year, month + 1, 0))]
    : [dateKey(new Date(year, 0, 1)), dateKey(new Date(year, 11, 31))]
}

function choosePeriod(value: Period) {
  period.value = value
  error.value = ''
  if (value !== 'custom') void filter()
}

async function filter() {
  error.value = ''
  if (!selected.value.length || busy.value) return
  const [startDate, endDate] = dateRange()
  if (startDate && endDate && startDate > endDate) {
    error.value = '开始日期不可晚于结束日期'
    return
  }
  const query = new URLSearchParams()
  if (!allSelected.value) {
    for (const id of selected.value) query.append('ledger_id', id)
  }
  if (startDate) query.set('start_date', startDate)
  if (endDate) query.set('end_date', endDate)

  const snapshot = {
    signature: signature.value,
    range:
      startDate || endDate
        ? (startDate || '不限开始日') + ' 至 ' + (endDate || '不限结束日')
        : '全部日期',
  }
  busy.value = true
  applied.value = null
  try {
    const statistics = await request<CombinedStatistics>('/api/statistics?' + query, {
      signal: controller.signal,
    })
    applied.value = { ...snapshot, statistics }
  } catch (failure) {
    error.value = readable(failure)
  } finally {
    busy.value = false
  }
}

onMounted(() => filter())
onUnmounted(() => controller.abort())
</script>

<template>
  <section>
    <AlertMessage :message="error" />
    <form id="stats-filter" class="panel statistics-filters" @submit.prevent="filter()">
      <fieldset :disabled="busy || ledger.loading">
        <legend class="statistics-legend">统计账本</legend>
        <div class="ledger-filter-actions">
          <span class="hint">已选 {{ selected.length }} / {{ ledger.books.length }} 本</span>
          <button
            type="button"
            class="text-button"
            :disabled="allSelected"
            @click="selected = ledger.books.map((book) => book.id)"
          >
            全选
          </button>
          <button
            type="button"
            class="text-button"
            :disabled="!selected.length"
            @click="selected = []"
          >
            清空
          </button>
        </div>
        <div class="statistics-ledgers">
          <label v-for="book in ledger.books" :key="book.id" class="checkbox-label">
            <input v-model="selected" type="checkbox" :value="book.id" />
            <span>{{ book.name }}</span>
            <small>{{ book.currency }}</small>
          </label>
        </div>
        <div class="statistics-periods">
          <div class="switch-group" role="group" aria-label="统计日期">
            <button
              v-for="[value, label] in periods"
              :key="value"
              type="button"
              :aria-pressed="period === value"
              @click="choosePeriod(value)"
            >
              {{ label }}
            </button>
          </div>
          <div :class="{ 'range-panel': period === 'custom' }">
            <template v-if="period === 'custom'">
              <label>收支开始日<input v-model="start" name="start_date" type="date" /></label>
              <label>收支结束日<input v-model="end" name="end_date" type="date" /></label>
            </template>
            <button type="submit" :disabled="!selected.length">查看统计</button>
          </div>
        </div>
      </fieldset>
    </form>
    <p v-if="!selected.length" class="hint" role="status">请选择至少一本账本。</p>
    <p v-else-if="busy" class="hint" role="status">正在统计…</p>
    <template v-else-if="applied?.signature === signature">
      <p class="hint" role="status">
        {{ applied.statistics.ledger_count }} 本账本 · {{ applied.range }}
        <template v-if="applied.statistics.groups.length > 1"> · 不同币种分开统计</template>
      </p>
      <StatisticsGroup
        v-for="group in applied.statistics.groups"
        :key="group.currency"
        :stats="group"
      />
      <p class="hint">退款按发生日冲减原消费分类，转账和还款不计入收支。</p>
    </template>
    <p v-else-if="selected.length && !error" class="hint">点击「查看统计」刷新结果。</p>
  </section>
</template>
