<script setup lang="ts">
import { ref, watch } from 'vue'
import { ledger, bookRequest, currentBook } from '../composables/ledger'
import { readable } from '../api/client'
import type { Statistics } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
const stats = ref<Statistics | null>(ledger.stats),
  start = ref(''),
  end = ref(''),
  error = ref(''),
  busy = ref(false)
let version = 0
watch(
  () => ledger.stats,
  (v) => (stats.value = v),
)
async function filter(reset = false) {
  if (reset) {
    start.value = ''
    end.value = ''
  }
  error.value = ''
  if (start.value && end.value && start.value > end.value) {
    error.value = '开始日期不可晚于结束日期'
    return
  }
  const mine = ++version
  busy.value = true
  try {
    const q = new URLSearchParams()
    if (start.value) q.set('start_date', start.value)
    if (end.value) q.set('end_date', end.value)
    const data = await bookRequest<Statistics>('/statistics?' + q)
    if (mine === version) stats.value = data
  } catch (e) {
    error.value = readable(e)
  } finally {
    if (mine === version) busy.value = false
  }
}
</script>
<template>
  <section>
    <div class="section-heading">
      <div>
        <h2>收支，一眼有数</h2>
        <p>余额与收支分开看，转账和还款不计入消费。</p>
      </div>
      <RouterLink to="/transactions" class="button-link">记一笔</RouterLink>
    </div>
    <AlertMessage :message="error" />
    <form id="stats-filter" class="range-panel" @submit.prevent="filter()">
      <label>收支开始日<input v-model="start" name="start_date" type="date" /></label
      ><span class="range-dash">—</span
      ><label>收支结束日<input v-model="end" name="end_date" type="date" /></label
      ><button class="secondary" :disabled="busy || ledger.loading">查看统计</button
      ><button type="button" class="text-button" :disabled="busy" @click="filter(true)">
        全部日期</button
      ><span class="hint">起止日均包含 · {{ currentBook()?.currency }}</span>
    </form>
    <div class="metrics">
      <article class="metric primary">
        <p>账户净额</p>
        <strong id="metric-balance"
          >{{ ledger.balances?.net_balance ?? '—' }} {{ currentBook()?.currency }}</strong
        ><small>开户余额 + 全部有效流水</small>
      </article>
      <article class="metric">
        <p>收入</p>
        <strong id="metric-income"
          >{{ stats?.total.income ?? '—' }} {{ currentBook()?.currency }}</strong
        ><small>所选日期范围</small>
      </article>
      <article class="metric">
        <p>净支出</p>
        <strong id="metric-expense"
          >{{ stats?.total.net_expense ?? '—' }} {{ currentBook()?.currency }}</strong
        ><small>原支出 − 范围内退款</small>
      </article>
      <article class="metric">
        <p>净收入</p>
        <strong id="metric-net"
          >{{ stats?.total.net_income ?? '—' }} {{ currentBook()?.currency }}</strong
        ><small>收入 − 净支出</small>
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
              <tr v-for="row in stats?.months" :key="row.month">
                <td>{{ row.month }}</td>
                <td>{{ row.income }}</td>
                <td>{{ row.net_expense }}</td>
                <td>{{ row.net_income }}</td>
              </tr>
              <tr v-if="!stats?.months.length">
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
              <tr v-for="row in stats?.categories" :key="row.category_id">
                <td>{{ row.name }}</td>
                <td>{{ row.kind === 'income' ? '收入' : '支出' }}</td>
                <td>{{ row.income }}</td>
                <td>{{ row.net_expense }}</td>
              </tr>
              <tr v-if="!stats?.categories.length">
                <td colspan="4" class="table-empty">所选范围暂无收支记录</td>
              </tr>
            </tbody>
          </table>
        </div>
      </article>
    </div>
    <p class="hint">
      账户净额含所有有效流水，包括未来日期；收支使用所选范围，退款按发生日冲减原消费分类。
    </p>
  </section>
</template>
