<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import {
  ledger,
  bookRequest,
  accountName,
  categoryName,
  mutate,
  refresh,
} from '../composables/ledger'
import { readable } from '../api/client'
import { kindNames, type Page, type Transaction } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
import ModalPanel from '../components/ModalPanel.vue'
import TransactionForm from '../components/TransactionForm.vue'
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
function refund(row: Transaction) {
  refundTarget.value = { ...row }
  document.getElementById('record-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
function openVoid(row: Transaction) {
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
    <TransactionForm :refund-target="refundTarget" @saved="load()" />
    <article class="panel">
      <div class="panel-heading">
        <h2>流水明细</h2>
        <span id="tx-total" class="hint">{{
          loading ? '正在加载…' : `共 ${total} 笔 · 每页20笔`
        }}</span>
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
      <div class="table-wrap">
        <table class="transactions">
          <thead>
            <tr>
              <th>日期 / 类型</th>
              <th>账户与分类</th>
              <th>金额</th>
              <th>备注</th>
              <th>状态 / 操作</th>
            </tr>
          </thead>
          <tbody id="transaction-rows">
            <tr v-for="row in rows" :key="row.id" :class="{ voided: row.status === 'void' }">
              <td>
                {{ row.date }}<span class="subtext">{{ kindNames[row.kind] }}</span>
              </td>
              <td>
                {{
                  [
                    row.source_account_id ? accountName(row.source_account_id) : '',
                    row.destination_account_id ? accountName(row.destination_account_id) : '',
                  ]
                    .filter(Boolean)
                    .join(' → ')
                }}<span class="subtext">{{
                  row.category_id ? categoryName(row.category_id) : '不计收支'
                }}</span>
              </td>
              <td class="money" :class="{ positive: ['income', 'refund'].includes(row.kind) }">
                {{ row.amount }}
              </td>
              <td class="memo-cell">
                {{ row.memo || '—'
                }}<span v-if="row.status === 'void'" class="subtext"
                  >作废原因：{{ row.void_reason }}</span
                >
              </td>
              <td>
                <span class="badge">{{ row.status === 'active' ? '有效' : '已作废' }}</span>
                <div v-if="row.status === 'active'" class="row-actions">
                  <button
                    v-if="row.kind === 'expense'"
                    type="button"
                    class="text-button"
                    :disabled="ledger.writing"
                    @click="refund(row)"
                  >
                    退款</button
                  ><button
                    type="button"
                    class="text-button"
                    :disabled="ledger.writing"
                    @click="openVoid(row)"
                  >
                    作废
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="!rows.length">
              <td colspan="5" class="table-empty">暂无符合条件的流水</td>
            </tr>
          </tbody>
        </table>
      </div>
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
