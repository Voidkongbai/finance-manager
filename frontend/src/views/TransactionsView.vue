<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { bookRequest } from '../composables/ledger'
import { readable } from '../api/client'
import { kindNames, type Page, type Transaction } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import EntryList from '../components/EntryList.vue'
import AccountSelect from '../components/AccountSelect.vue'
const filters = reactive({
  start_date: '',
  end_date: '',
  kind: '',
  account_id: '',
  status: 'active',
})
const rows = ref<Transaction[]>([]),
  total = ref(0),
  offset = ref(0),
  loading = ref(false),
  error = ref('')
let version = 0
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
    q.set('limit', '20')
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
    account_id: '',
    status: 'active',
  })
  load(true)
}
async function reload() {
  await load()
  if (offset.value > 0 && offset.value >= total.value) {
    offset.value = Math.max(0, Math.floor((total.value - 1) / 20) * 20)
    await load()
  }
}
async function page(delta: number) {
  if (loading.value) return
  offset.value = Math.max(0, offset.value + delta)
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
        <button class="secondary" :disabled="loading || offset === 0" @click="page(-20)">
          上一页</button
        ><span id="page-info"
          >第 {{ Math.floor(offset / 20) + 1 }} / {{ Math.max(1, Math.ceil(total / 20)) }} 页</span
        ><button class="secondary" :disabled="loading || offset + 20 >= total" @click="page(20)">
          下一页
        </button>
      </div>
    </article>
  </section>
</template>
