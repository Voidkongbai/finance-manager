<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ledger } from '../composables/ledger'
import { readable, request } from '../api/client'
import type { CombinedStatistics } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import StatisticsGroup from '../components/StatisticsGroup.vue'

const selected = ref(ledger.id ? [ledger.id] : [])
const start = ref('')
const end = ref('')
const error = ref('')
const busy = ref(false)
const result = ref<CombinedStatistics | null>(null)
const applied = ref({ signature: '', period: '' })
const controller = new AbortController()

const signature = computed(() =>
  JSON.stringify([selected.value.slice().sort(), start.value, end.value]),
)
const allSelected = computed(() => selected.value.length === ledger.books.length)

async function filter(resetDates = false) {
  if (resetDates) {
    start.value = ''
    end.value = ''
  }
  error.value = ''
  if (!selected.value.length || busy.value) return
  if (start.value && end.value && start.value > end.value) {
    error.value = '开始日期不可晚于结束日期'
    return
  }
  const query = new URLSearchParams()
  if (!allSelected.value) {
    for (const id of selected.value) query.append('ledger_id', id)
  }
  if (start.value) query.set('start_date', start.value)
  if (end.value) query.set('end_date', end.value)

  const snapshot = {
    signature: signature.value,
    period:
      start.value || end.value
        ? (start.value || '不限开始日') + ' 至 ' + (end.value || '不限结束日')
        : '全部日期',
  }
  busy.value = true
  try {
    result.value = await request<CombinedStatistics>('/api/statistics?' + query, {
      signal: controller.signal,
    })
    applied.value = snapshot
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
        <div class="range-panel">
          <label>收支开始日<input v-model="start" name="start_date" type="date" /></label>
          <label>收支结束日<input v-model="end" name="end_date" type="date" /></label>
          <button type="submit" :disabled="!selected.length">查看统计</button>
          <button
            type="button"
            class="text-button"
            :disabled="!selected.length"
            @click="filter(true)"
          >
            全部日期
          </button>
        </div>
      </fieldset>
    </form>
    <p v-if="!selected.length" class="hint" role="status">请选择至少一本账本。</p>
    <p v-else-if="busy" class="hint" role="status">正在统计…</p>
    <template v-else-if="result && applied.signature === signature">
      <p class="hint" role="status">
        {{ result.ledger_count }} 本账本 · {{ applied.period }}
        <template v-if="result.groups.length > 1"> · 不同币种分开统计</template>
      </p>
      <StatisticsGroup v-for="group in result.groups" :key="group.currency" :stats="group" />
      <p class="hint">退款按发生日冲减原消费分类，转账和还款不计入收支。</p>
    </template>
    <p v-else-if="selected.length && !error" class="hint">点击「查看统计」刷新结果。</p>
  </section>
</template>
