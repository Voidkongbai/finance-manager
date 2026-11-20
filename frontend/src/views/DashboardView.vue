<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { bookRequest, currentBook, ledger } from '../composables/ledger'
import { readable } from '../api/client'
import type { Page, Transaction } from '../types'
import { money } from '../utils/finance'
import AlertMessage from '../components/AlertMessage.vue'
import EntryList from '../components/EntryList.vue'

const entries = ref<Transaction[]>([])
const busy = ref(true)
const loaded = ref(false)
const error = ref('')
const assetBalance = computed(
  () =>
    ledger.globalBalances?.groups.find((group) => group.currency === currentBook()?.currency)
      ?.net_balance,
)

async function load() {
  busy.value = true
  error.value = ''
  try {
    const result = await bookRequest<Page<Transaction>>('/transactions?sort=newest&limit=6')
    entries.value = result.items
    loaded.value = true
  } catch (e) {
    error.value = readable(e)
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>

<template>
  <section class="dashboard">
    <div class="summary-hero">
      <div class="summary-main">
        <p class="summary-label">
          全局账户净额 <span>{{ currentBook()?.currency }}</span>
        </p>
        <strong id="metric-balance" class="hero-number">{{
          money(assetBalance ?? (ledger.globalBalances ? '0.00' : '—'))
        }}</strong>
        <div class="summary-links">
          <RouterLink to="/accounts" class="summary-link"
            >查看资金账户 <span aria-hidden="true">↗</span></RouterLink
          >
          <RouterLink to="/assets" class="summary-link"
            >实物资产 <span aria-hidden="true">↗</span></RouterLink
          >
        </div>
      </div>
      <div class="summary-period">
        <p class="summary-label">累计收支</p>
        <div class="summary-totals">
          <div>
            <span>收入</span
            ><strong id="metric-income">{{ money(ledger.stats?.total.income ?? '—') }}</strong>
          </div>
          <div>
            <span>净支出</span
            ><strong id="metric-expense">{{
              money(ledger.stats?.total.net_expense ?? '—')
            }}</strong>
          </div>
          <div>
            <span>净收入</span
            ><strong id="metric-net">{{ money(ledger.stats?.total.net_income ?? '—') }}</strong>
          </div>
        </div>
      </div>
    </div>
    <p class="dashboard-tools">
      <RouterLink class="quiet-link" to="/recurring">周期账单 ↗</RouterLink>
    </p>
    <article class="panel">
      <div class="panel-heading">
        <h2>最近流水</h2>
        <RouterLink class="quiet-link" to="/transactions">全部流水 ↗</RouterLink>
      </div>
      <AlertMessage :message="error" />
      <p v-if="busy && !entries.length" class="hint" role="status">正在读取流水…</p>
      <EntryList v-if="loaded" :rows="entries" grouped @changed="load" />
    </article>
  </section>
</template>
