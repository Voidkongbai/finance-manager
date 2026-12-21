<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { bookRequest, ledger } from '../composables/ledger'
import { readable } from '../api/client'
import { kindNames, type Page, type Transaction } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import EntryList from '../components/EntryList.vue'
import AccountSelect from '../components/AccountSelect.vue'

const PAGE_SIZE = 20

const filters = reactive({
  start_date: '',
  end_date: '',
  kind: '',
  category_id: '',
  account_id: '',
  status: 'active',
})
const rows = ref<Transaction[]>([]),
  total = ref(0),
  offset = ref(0),
  loading = ref(false),
  error = ref(''),
  jumpPage = ref('1')
let version = 0

const expenseCategories = computed(() =>
  ledger.categories.filter((item) => item.kind === 'expense'),
)
const incomeCategories = computed(() => ledger.categories.filter((item) => item.kind === 'income'))
const categoryDisabled = computed(() => filters.kind === 'transfer' || filters.kind === 'repayment')
const showExpenseGroup = computed(
  () => filters.kind === '' || filters.kind === 'expense' || filters.kind === 'refund',
)
const showIncomeGroup = computed(
  () => filters.kind === '' || filters.kind === 'income' || filters.kind === 'refund',
)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const currentPage = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)

watch(
  () => filters.kind,
  (kind) => {
    if (!filters.category_id) return
    if (kind === 'transfer' || kind === 'repayment') {
      filters.category_id = ''
      return
    }
    if (kind === 'expense' || kind === 'income') {
      const selected = ledger.categories.find((item) => item.id === filters.category_id)
      if (selected && selected.kind !== kind) filters.category_id = ''
    }
  },
)

watch(currentPage, (pageNum) => {
  jumpPage.value = String(pageNum)
})

async function load(reset = false) {
  if (reset) offset.value = 0
  error.value = ''
  if (filters.start_date && filters.end_date && filters.start_date > filters.end_date) {
    error.value = '开始日期不可晚于结束日期'
    return
  }
  const mine = ++version
  loading.value = true
  try {
    const q = new URLSearchParams(Object.entries(filters).filter(([, v]) => v))
    q.set('sort', 'newest')
    q.set('limit', String(PAGE_SIZE))
    q.set('offset', String(offset.value))
    const data = await bookRequest<Page<Transaction>>('/transactions?' + q)
    if (mine === version) {
      rows.value = data.items
      total.value = data.total
    }
  } catch (e) {
    if (mine === version) error.value = readable(e)
  } finally {
    if (mine === version) loading.value = false
  }
}
function reset() {
  Object.assign(filters, {
    start_date: '',
    end_date: '',
    kind: '',
    category_id: '',
    account_id: '',
    status: 'active',
  })
  load(true)
}
async function reload() {
  await load()
  if (offset.value > 0 && offset.value >= total.value) {
    offset.value = Math.max(0, Math.floor((total.value - 1) / PAGE_SIZE) * PAGE_SIZE)
    await load()
  }
}
async function page(delta: number) {
  if (loading.value) return
  offset.value = Math.max(0, offset.value + delta)
  await load()
}
async function goToPage() {
  if (loading.value) return
  const parsed = Number.parseInt(String(jumpPage.value).trim(), 10)
  if (!Number.isFinite(parsed)) {
    jumpPage.value = String(currentPage.value)
    return
  }
  const target = Math.min(totalPages.value, Math.max(1, parsed))
  jumpPage.value = String(target)
  if (target === currentPage.value) return
  offset.value = (target - 1) * PAGE_SIZE
  await load()
}
onMounted(() => load())
</script>
<template>
  <section>
    <article class="panel transaction-register" :aria-busy="loading">
      <div class="panel-heading">
        <h2>流水明细</h2>
        <span id="tx-total" class="hint" role="status">{{
          loading ? '正在加载…' : '共 ' + total + ' 笔'
        }}</span>
        <RouterLink to="/record" class="button-link">记一笔</RouterLink>
      </div>
      <AlertMessage :message="error" />
      <form id="tx-filter" class="filters" aria-label="筛选流水" @submit.prevent="load(true)">
        <label>开始日<input v-model="filters.start_date" name="start_date" type="date" /></label
        ><label>结束日<input v-model="filters.end_date" name="end_date" type="date" /></label
        ><label
          >类型<select v-model="filters.kind" name="kind">
            <option value="">全部类型</option>
            <option v-for="(label, value) in kindNames" :key="value" :value="value">
              {{ label }}
            </option>
          </select></label
        ><label
          >分类<select
            v-model="filters.category_id"
            name="category_id"
            :disabled="categoryDisabled"
          >
            <option value="">{{ categoryDisabled ? '转账/还款无分类' : '全部分类' }}</option>
            <template v-if="showExpenseGroup && showIncomeGroup">
              <optgroup v-if="expenseCategories.length" label="支出分类">
                <option v-for="item in expenseCategories" :key="item.id" :value="item.id">
                  {{ item.name }}
                </option>
              </optgroup>
              <optgroup v-if="incomeCategories.length" label="收入分类">
                <option v-for="item in incomeCategories" :key="item.id" :value="item.id">
                  {{ item.name }}
                </option>
              </optgroup>
            </template>
            <template v-else-if="showExpenseGroup">
              <option v-for="item in expenseCategories" :key="item.id" :value="item.id">
                {{ item.name }}
              </option>
            </template>
            <template v-else-if="showIncomeGroup">
              <option v-for="item in incomeCategories" :key="item.id" :value="item.id">
                {{ item.name }}
              </option>
            </template>
          </select></label
        ><label>账户<AccountSelect v-model="filters.account_id" name="account_id" all /></label
        ><label
          >状态<select v-model="filters.status" name="status">
            <option value="active">有效</option>
            <option value="void">已作废</option>
            <option value="all">全部状态</option>
          </select></label
        >
        <div class="filter-actions">
          <button type="submit" class="secondary" :disabled="loading">筛选</button>
          <button type="button" class="text-button" :disabled="loading" @click="reset">重置</button>
        </div>
      </form>
      <p v-if="loading && !rows.length" class="hint" role="status">正在加载流水…</p>
      <EntryList v-if="!loading || rows.length" :rows="rows" detailed grouped @changed="reload" />
      <div class="pagination">
        <div class="pagination-nav">
          <button
            type="button"
            class="secondary"
            :disabled="loading || offset === 0"
            @click="page(-PAGE_SIZE)"
          >
            上一页</button
          ><span id="page-info">第 {{ currentPage }} / {{ totalPages }} 页</span
          ><button
            type="button"
            class="secondary"
            :disabled="loading || offset + PAGE_SIZE >= total"
            @click="page(PAGE_SIZE)"
          >
            下一页
          </button>
        </div>
        <form
          class="pagination-jump"
          aria-label="跳转到指定页"
          novalidate
          @submit.prevent="goToPage"
        >
          <label class="pagination-jump-label" for="tx-page-jump">跳至</label>
          <input
            id="tx-page-jump"
            v-model="jumpPage"
            class="pagination-jump-input"
            name="page"
            type="number"
            inputmode="numeric"
            min="1"
            :max="totalPages"
            :disabled="loading || totalPages <= 1"
            aria-label="目标页码"
          />
          <span class="pagination-jump-unit">页</span>
          <button type="submit" class="secondary" :disabled="loading || totalPages <= 1">
            跳转
          </button>
        </form>
      </div>
    </article>
  </section>
</template>
