<script setup lang="ts">
import { nextTick, onMounted, reactive, ref } from 'vue'
import { ledger, bookRequest, mutate, refresh } from '../composables/ledger'
import { readable } from '../api/client'
import { kindNames, type Page, type Transaction } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import ModalPanel from '../components/ModalPanel.vue'
import TransactionForm from '../components/TransactionForm.vue'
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
  error = ref(''),
  refundTarget = ref<Transaction | null>(null),
  composing = ref(false),
  voidTarget = ref<Transaction | null>(null),
  reason = ref(''),
  confirmed = ref(false),
  voidError = ref('')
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
    error.value = readable(e)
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
async function refund(row: Transaction) {
  if (ledger.writing) return
  refundTarget.value = { ...row }
  composing.value = true
  await nextTick()
  document.getElementById('record-panel')?.scrollIntoView({ block: 'start' })
}
function closeComposer() {
  composing.value = false
  refundTarget.value = null
}
function openVoid(row: Transaction) {
  if (ledger.writing) return
  voidTarget.value = row
  reason.value = ''
  confirmed.value = false
  voidError.value = ''
}
async function voidRow() {
  if (!voidTarget.value || !confirmed.value) return
  const id = voidTarget.value.id
  voidError.value = ''
  try {
    await mutate(async (c) => {
      await bookRequest(
        `/transactions/${id}/void`,
        { method: 'POST', json: { reason: reason.value } },
        c,
      )
      voidTarget.value = null
      reason.value = ''
      await refresh()
      await load()
    })
  } catch (e) {
    voidError.value = readable(e)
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
    <TransactionForm v-if="composing" :refund-target="refundTarget" @saved="load()" />
    <div v-if="composing" class="return-to-bills">
      <button type="button" class="secondary" :disabled="ledger.writing" @click="closeComposer">
        收起记账
      </button>
    </div>
    <article class="panel">
      <div class="panel-heading">
        <h2>流水明细</h2>
        <span id="tx-total" class="hint">{{ loading ? '正在加载…' : '共 ' + total + ' 笔' }}</span>
        <RouterLink to="/record" class="button-link">记一笔</RouterLink>
      </div>
      <AlertMessage :message="error" />
      <form id="tx-filter" class="filters" @submit.prevent="load(true)">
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
        ><button class="secondary" :disabled="loading">筛选</button
        ><button type="button" class="text-button" @click="reset">重置</button>
      </form>
      <EntryList :rows="rows" grouped actions @refund="refund" @void="openVoid" />
      <div class="pagination">
        <button class="secondary" :disabled="loading || offset === 0" @click="page(-20)">
          上一页</button
        ><span id="page-info">第 {{ Math.floor(offset / 20) + 1 }} 页</span
        ><button class="secondary" :disabled="loading || offset + 20 >= total" @click="page(20)">
          下一页
        </button>
      </div>
    </article>
    <ModalPanel
      :open="!!voidTarget"
      title="作废流水"
      :busy="ledger.writing"
      @close="voidTarget = null"
      ><form id="void-form" @submit.prevent="voidRow">
        <fieldset :disabled="ledger.writing">
          <p>
            {{ voidTarget?.date }} · {{ voidTarget ? kindNames[voidTarget.kind] : '' }} ·
            {{ voidTarget?.amount }}
          </p>
          <label
            >作废原因<textarea
              v-model="reason"
              name="reason"
              required
              maxlength="500"
              rows="3"
            ></textarea></label
          ><label class="checkbox-label"
            ><input
              v-model="confirmed"
              name="confirm"
              type="checkbox"
              required
            />我确认作废，余额与统计将重新计算，原记录会保留。</label
          ><AlertMessage :message="voidError" /><button class="danger">确认作废</button>
        </fieldset>
      </form></ModalPanel
    >
  </section>
</template>
