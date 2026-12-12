<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { bookRequest, currentBook, ledger } from '../composables/ledger'
import { readable } from '../api/client'
import { calendarAmount, cents, dateKey, decimal, money, validDateKey } from '../utils/finance'
import type { Page, Transaction } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import EntryList from '../components/EntryList.vue'

const route = useRoute()
const today = dateKey()
const initialDate = validDateKey(route.query.date) ? route.query.date : today
const month = ref(initialDate.slice(0, 7))
const selected = ref(initialDate)
const rows = ref<Transaction[]>([])
const loading = ref(false)
const error = ref('')
const showAmounts = ref(true)
let requestVersion = 0

const bounds = computed(() => {
  const first = new Date(month.value + '-01T12:00:00')
  const last = new Date(first.getTime())
  last.setMonth(first.getMonth() + 1, 0)
  return { first, last }
})
const grid = computed(() => {
  const start = new Date(bounds.value.first.getTime())
  const leading = (start.getDay() + 6) % 7
  start.setDate(start.getDate() - leading)
  const count = Math.ceil((leading + bounds.value.last.getDate()) / 7) * 7
  return Array.from({ length: count }, (_, idx) => {
    const date = new Date(start.getTime())
    date.setDate(start.getDate() + idx)
    const key = dateKey(date)
    return { key, day: date.getDate(), inMonth: key.startsWith(month.value + '-') }
  })
})
const byDate = computed(() => {
  const result = new Map<string, { rows: Transaction[]; income: bigint; spending: bigint }>()
  for (const row of rows.value) {
    const bucket = result.get(row.date) ?? { rows: [], income: 0n, spending: 0n }
    bucket.rows.push(row)
    if (row.kind === 'income') bucket.income += cents(row.amount)
    if (row.kind === 'expense') bucket.spending += cents(row.amount)
    if (row.kind === 'refund') {
      if (row.refund_original_kind === 'income') bucket.income -= cents(row.amount)
      else bucket.spending -= cents(row.amount)
    }
    result.set(row.date, bucket)
  }
  return result
})
const lastRecordedMonth = computed(() => ledger.stats?.months.at(-1)?.month)
const activeDay = computed(() => byDate.value.get(selected.value))
const monthLabel = computed(() =>
  new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'long' }).format(bounds.value.first),
)

function changeMonth(step: number) {
  const next = new Date(bounds.value.first.getTime())
  next.setMonth(next.getMonth() + step)
  pick(dateKey(next))
}

function pick(value: string) {
  if (!validDateKey(value)) return
  selected.value = value
  month.value = value.slice(0, 7)
}

function chooseMonthInput(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.value && validDateKey(input.value + '-01')) {
    pick(input.value + '-01')
  } else {
    input.value = month.value
  }
}

watch(
  () => route.query.date,
  (next) => {
    if (validDateKey(next)) pick(next)
  },
)

async function load() {
  const mine = ++requestVersion
  error.value = ''
  loading.value = true
  const start = dateKey(bounds.value.first)
  const end = dateKey(bounds.value.last)
  try {
    const entries: Transaction[] = []
    let offset = 0
    do {
      const data = await bookRequest<Page<Transaction>>(
        '/transactions?' +
          new URLSearchParams({
            start_date: start,
            end_date: end,
            status: 'active',
            limit: '200',
            offset: String(offset),
          }),
      )
      if (mine !== requestVersion) return
      entries.push(...data.items)
      offset += data.items.length
      if (!data.items.length || offset >= data.total) break
    } while (true)
    rows.value = entries
  } catch (e) {
    if (mine === requestVersion) error.value = readable(e)
  } finally {
    if (mine === requestVersion) loading.value = false
  }
}
watch(
  month,
  () => {
    rows.value = []
    load()
  },
  { immediate: true },
)
</script>

<template>
  <section class="calendar-layout">
    <article class="panel calendar-panel">
      <div class="calendar-header">
        <div class="month-controls">
          <button
            type="button"
            class="secondary icon-button"
            aria-label="上个月"
            @click="changeMonth(-1)"
          >
            ‹
          </button>
          <h2>{{ monthLabel }}</h2>
          <button
            type="button"
            class="secondary icon-button"
            aria-label="下个月"
            @click="changeMonth(1)"
          >
            ›
          </button>
        </div>
        <div class="calendar-jump">
          <button
            v-if="lastRecordedMonth && lastRecordedMonth !== month"
            type="button"
            class="text-button"
            @click="pick(lastRecordedMonth + '-01')"
          >
            最近有收支
          </button>
          <button type="button" class="text-button" @click="pick(today)">今天</button>
          <label class="month-input"
            >选择月份
            <input type="month" :value="month" @change="chooseMonthInput" />
          </label>
        </div>
      </div>
      <div class="calendar-grid" :aria-busy="loading">
        <div
          v-for="label in ['一', '二', '三', '四', '五', '六', '日']"
          :key="label"
          class="weekday"
        >
          {{ label }}
        </div>
        <button
          v-for="cell in grid"
          :key="cell.key"
          type="button"
          class="calendar-day"
          :class="{
            outside: !cell.inMonth,
            today: cell.key === today,
            activity: byDate.has(cell.key),
          }"
          :aria-label="cell.key"
          :aria-pressed="cell.key === selected"
          @click="pick(cell.key)"
        >
          <span>{{ cell.day }}</span>
          <template v-if="showAmounts">
            <small
              v-if="byDate.get(cell.key)?.income"
              :class="byDate.get(cell.key)!.income < 0n ? 'expense-text' : 'positive'"
              :title="decimal(byDate.get(cell.key)!.income)"
              >{{ byDate.get(cell.key)!.income < 0n ? '−' : '+'
              }}{{ calendarAmount(byDate.get(cell.key)!.income) }}</small
            >
            <small
              v-if="byDate.get(cell.key)?.spending"
              :class="byDate.get(cell.key)!.spending < 0n ? 'positive' : 'expense-text'"
              :title="decimal(byDate.get(cell.key)!.spending)"
              >{{ byDate.get(cell.key)!.spending < 0n ? '退' : '−'
              }}{{ calendarAmount(byDate.get(cell.key)!.spending) }}</small
            >
          </template>
        </button>
      </div>
      <label class="checkbox-label calendar-toggle"
        ><input type="checkbox" v-model="showAmounts" />在日历上显示收支金额</label
      >
      <AlertMessage :message="error" />
    </article>
    <article class="panel day-panel">
      <div class="panel-heading">
        <h2>{{ selected }}</h2>
        <RouterLink class="button-link" :to="{ path: '/record', query: { date: selected } }"
          >记一笔</RouterLink
        >
      </div>
      <p v-if="loading && !rows.length" class="hint" role="status">正在读取当月流水…</p>
      <template v-if="!error">
        <p v-if="activeDay" class="day-totals">
          收入 {{ money(decimal(activeDay.income)) }} · 净支出
          {{ money(decimal(activeDay.spending)) }} {{ currentBook()?.currency }}
        </p>
        <EntryList :rows="activeDay?.rows ?? []" @changed="load" />
      </template>
    </article>
  </section>
</template>
