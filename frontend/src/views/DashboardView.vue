<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { auth } from '../composables/auth'
import { bookRequest, currentBook, ledger } from '../composables/ledger'
import { readable } from '../api/client'
import type { Page, Transaction } from '../types'
import { dateKey, money } from '../utils/finance'
import { seedCalendarMonthCache } from '../composables/calendar-cache'
import { readDashboardSnapshot, saveDashboardSnapshot } from '../utils/local-cache'
import AlertMessage from '../components/AlertMessage.vue'
import EntryList from '../components/EntryList.vue'

const MONTH_BATCH_SIZE = 200
const FALLBACK_LIMIT = 20

const entries = ref<Transaction[]>([])
const total = ref(0)
const fallbackRecent = ref(false)
const busy = ref(true)
const loadingMore = ref(false)
const loaded = ref(false)
const error = ref('')
let version = 0

const assetBalance = computed(
  () =>
    ledger.globalBalances?.groups.find((group) => group.currency === currentBook()?.currency)
      ?.net_balance,
)
const hasMore = computed(() => !fallbackRecent.value && entries.value.length < total.value)

function currentMonthRange(): [string, string] {
  const today = new Date()
  const year = today.getFullYear()
  const month = today.getMonth()
  return [dateKey(new Date(year, month, 1)), dateKey(new Date(year, month + 1, 0))]
}

async function load() {
  const mine = ++version
  error.value = ''
  const [startDate, endDate] = currentMonthRange()
  const monthKey = startDate.slice(0, 7)
  const uid = auth.user?.id
  const ledgerId = ledger.id

  let usedCache = false
  if (uid && ledgerId) {
    const cached = await readDashboardSnapshot(uid, ledgerId)
    if (mine !== version) return
    if (cached && cached.monthKey === monthKey) {
      entries.value = cached.items
      total.value = cached.total
      fallbackRecent.value = cached.fallbackRecent
      loaded.value = true
      usedCache = true
    }
  }

  busy.value = !usedCache
  try {
    const query = new URLSearchParams({
      start_date: startDate,
      end_date: endDate,
      sort: 'newest',
      limit: String(MONTH_BATCH_SIZE),
      offset: '0',
    })
    const monthResult = await bookRequest<Page<Transaction>>('/transactions?' + query)
    if (mine !== version) return
    // 当月流水完整拉回时同步写入日历月度缓存，从首页切入日历可 0ms 瞬出
    if (ledgerId && monthResult.total <= MONTH_BATCH_SIZE) {
      seedCalendarMonthCache(uid || '', ledgerId, monthKey, monthResult.items)
    }
    if (monthResult.total > 0) {
      fallbackRecent.value = false
      entries.value = monthResult.items
      total.value = monthResult.total
    } else {
      const recentResult = await bookRequest<Page<Transaction>>(
        `/transactions?sort=newest&limit=${FALLBACK_LIMIT}`,
      )
      if (mine !== version) return
      fallbackRecent.value = recentResult.items.length > 0
      entries.value = recentResult.items
      total.value = recentResult.total
    }
    loaded.value = true
    if (uid && ledgerId) {
      void saveDashboardSnapshot(uid, ledgerId, {
        monthKey,
        items: entries.value,
        total: total.value,
        fallbackRecent: fallbackRecent.value,
      })
    }
  } catch (e) {
    if (mine === version && !usedCache) error.value = readable(e)
  } finally {
    if (mine === version) busy.value = false
  }
}

async function loadMore() {
  if (busy.value || loadingMore.value || !hasMore.value) return
  const mine = version
  loadingMore.value = true
  error.value = ''
  try {
    const [startDate, endDate] = currentMonthRange()
    const query = new URLSearchParams({
      start_date: startDate,
      end_date: endDate,
      sort: 'newest',
      limit: String(MONTH_BATCH_SIZE),
      offset: String(entries.value.length),
    })
    const more = await bookRequest<Page<Transaction>>('/transactions?' + query)
    if (mine !== version) return
    const existing = new Set(entries.value.map((item) => item.id))
    const appended = more.items.filter((item) => !existing.has(item.id))
    entries.value = [...entries.value, ...appended]
    total.value = more.total
  } catch (e) {
    if (mine === version) error.value = readable(e)
  } finally {
    if (mine === version) loadingMore.value = false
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
    <div class="dashboard-grid">
      <nav class="panel dashboard-shortcuts" aria-label="常用入口">
        <h2>常用入口</h2>
        <RouterLink to="/accounts"
          ><span class="entry-icon" aria-hidden="true">▤</span>资金账户<span aria-hidden="true"
            >›</span
          ></RouterLink
        >
        <RouterLink to="/assets"
          ><span class="entry-icon" aria-hidden="true">◇</span>实物资产<span aria-hidden="true"
            >›</span
          ></RouterLink
        >
        <RouterLink to="/recurring"
          ><span class="entry-icon" aria-hidden="true">↻</span>周期账单<span aria-hidden="true"
            >›</span
          ></RouterLink
        >
      </nav>
      <article class="panel dashboard-entries" :aria-busy="busy || loadingMore">
        <div class="panel-heading">
          <h2>{{ fallbackRecent ? '最近流水' : '本月流水' }}</h2>
          <span v-if="loaded && !fallbackRecent" class="hint" role="status">
            共 {{ total }} 笔
          </span>
          <RouterLink class="quiet-link" to="/transactions">全部流水 ↗</RouterLink>
        </div>
        <AlertMessage :message="error" />
        <p v-if="fallbackRecent" class="hint dashboard-fallback-note" role="status">
          本月暂无流水，已为你展示最近 {{ entries.length }} 笔
        </p>
        <p v-if="busy && !entries.length" class="hint" role="status">正在读取流水…</p>
        <EntryList v-if="loaded" :rows="entries" grouped @changed="load" />
        <div v-if="hasMore" class="dashboard-more">
          <button type="button" class="secondary" :disabled="loadingMore" @click="loadMore">
            {{ loadingMore ? '正在加载…' : `加载更多（已显示 ${entries.length} / ${total} 笔）` }}
          </button>
        </div>
      </article>
    </div>
  </section>
</template>
