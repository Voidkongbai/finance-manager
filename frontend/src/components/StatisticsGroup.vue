<script setup lang="ts">
import { computed, ref } from 'vue'
import { categoryGlyph } from '../utils/category-icons'
import { cents, money, percent } from '../utils/finance'
import type { CombinedStatistics } from '../types'

const props = defineProps<{ stats: CombinedStatistics['groups'][number] }>()
const categoryMode = ref<'net_expense' | 'income'>('net_expense')
const trendSeries = [
  { label: '收入', metric: 'income', color: 'income' },
  { label: '净支出', metric: 'net_expense', color: 'expense' },
] as const
const months = computed(() => props.stats.months.slice(-12).reverse())
const monthMax = computed(() =>
  months.value.reduce((maximum, row) => {
    const values = [cents(row.income), cents(row.net_expense)]
    return values.reduce((max, value) => {
      const absolute = value < 0n ? -value : value
      return absolute > max ? absolute : max
    }, maximum)
  }, 0n),
)
const categoryRows = computed(() =>
  props.stats.categories
    .filter((row) => row.kind === (categoryMode.value === 'income' ? 'income' : 'expense'))
    .map((row) => ({ ...row, value: cents(row[categoryMode.value]) }))
    .sort((a, b) => (b.value > a.value ? 1 : b.value < a.value ? -1 : 0)),
)
const categoryMax = computed(() =>
  categoryRows.value.reduce((maximum, row) => {
    const value = row.value < 0n ? -row.value : row.value
    return value > maximum ? value : maximum
  }, 0n),
)
</script>

<template>
  <section class="statistics-group" :aria-label="stats.currency + ' 统计'">
    <div class="panel-heading">
      <h2>{{ stats.currency }}</h2>
      <span class="hint">{{ stats.ledger_count }} 本账本</span>
    </div>
    <div class="metrics stats-metrics">
      <article class="metric">
        <p>收入</p>
        <strong data-metric="metric-income">{{ money(stats.total.income) }}</strong>
      </article>
      <article class="metric">
        <p>净支出</p>
        <strong data-metric="metric-expense">{{ money(stats.total.net_expense) }}</strong>
      </article>
      <article class="metric primary">
        <p>净收入</p>
        <strong data-metric="metric-net">{{ money(stats.total.net_income) }}</strong>
      </article>
    </div>
    <div class="two-columns stats-charts">
      <article class="panel">
        <div class="panel-heading">
          <h2>月度趋势</h2>
          <span v-if="(stats.months.length ?? 0) > 12" class="hint">最近 12 个有流水的月份</span>
        </div>
        <p v-if="!months.length" class="hint">所选范围暂无收支记录。</p>
        <div v-else class="trend-list">
          <div v-for="row in months" :key="row.month" class="trend-row">
            <strong>{{ row.month }}</strong>
            <div v-for="series in trendSeries" :key="series.metric" class="meter-row">
              <span>{{ series.label }}</span>
              <meter
                :data-color="
                  (series.metric === 'income') !== cents(row[series.metric]) < 0n
                    ? 'income'
                    : 'expense'
                "
                min="0"
                max="100"
                :value="percent(cents(row[series.metric]), monthMax)"
                :aria-label="series.label + ' ' + row[series.metric]"
              />
              <b>{{ money(row[series.metric]) }}</b>
            </div>
          </div>
        </div>
      </article>
      <article class="panel">
        <div class="panel-heading">
          <h2>分类分布</h2>
          <div class="switch-group" role="group" aria-label="分类统计口径">
            <button
              type="button"
              :aria-pressed="categoryMode === 'net_expense'"
              @click="categoryMode = 'net_expense'"
            >
              净支出
            </button>
            <button
              type="button"
              :aria-pressed="categoryMode === 'income'"
              @click="categoryMode = 'income'"
            >
              收入
            </button>
          </div>
        </div>
        <p v-if="!categoryRows.length" class="hint">所选范围暂无相关分类记录。</p>
        <div v-for="row in categoryRows" :key="row.category_id" class="category-meter">
          <div>
            <span
              ><span aria-hidden="true">{{ categoryGlyph(row.icon) }}</span> {{ row.name }}</span
            ><strong>{{ money(row[categoryMode]) }}</strong>
          </div>
          <meter
            min="0"
            max="100"
            :data-color="(categoryMode === 'income') !== row.value < 0n ? 'income' : 'expense'"
            :value="percent(row.value, categoryMax)"
            :aria-label="row.name + ' ' + row[categoryMode]"
          />
        </div>
      </article>
    </div>
    <div class="two-columns">
      <article class="panel">
        <h2>每月收支</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>收入</th>
                <th>净支出</th>
                <th>净收入</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in stats.months" :key="row.month">
                <td>{{ row.month }}</td>
                <td>{{ money(row.income) }}</td>
                <td>{{ money(row.net_expense) }}</td>
                <td>{{ money(row.net_income) }}</td>
              </tr>
              <tr v-if="!stats.months.length">
                <td colspan="4" class="table-empty">所选范围暂无收支记录</td>
              </tr>
            </tbody>
          </table>
        </div>
      </article>
      <article class="panel">
        <h2>分类统计</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>分类</th>
                <th>类型</th>
                <th>收入</th>
                <th>净支出</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in stats.categories" :key="row.category_id">
                <td>
                  <span aria-hidden="true">{{ categoryGlyph(row.icon) }}</span> {{ row.name }}
                </td>
                <td>{{ row.kind === 'income' ? '收入' : '支出' }}</td>
                <td>{{ money(row.income) }}</td>
                <td>{{ money(row.net_expense) }}</td>
              </tr>
              <tr v-if="!stats.categories.length">
                <td colspan="4" class="table-empty">所选范围暂无收支记录</td>
              </tr>
            </tbody>
          </table>
        </div>
      </article>
    </div>
  </section>
</template>
