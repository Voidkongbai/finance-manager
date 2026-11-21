<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  amountText,
  assetStatuses,
  type AssetDetail,
  type AssetStatus,
} from '../utils/physical-assets'

const props = defineProps<{ item: AssetDetail; day: string; busy: boolean; categoryName: string }>()
const emit = defineEmits<{
  edit: []
  status: [status: AssetStatus]
  valuation: [value: { date: string; amount: string; note: string }]
}>()
const state = ref(props.item.status)
const valuation = reactive({ date: props.item.status_date ?? props.day, amount: '', note: '' })
watch(
  () => props.item,
  (item, previous) => {
    state.value = item.status
    if (item.status !== previous.status || item.latest_valuation !== previous.latest_valuation) {
      valuation.date = item.status_date ?? props.day
      valuation.amount = ''
      valuation.note = ''
    }
  },
)
const nextStatus = computed(() => state.value !== props.item.status)
</script>

<template>
  <div class="asset-detail-cost">
    <span>日均分摊</span>
    <strong>{{ amountText(item.daily_cost) }}/天</strong>
    <small>购入总成本 {{ amountText(item.cost) }} ÷ {{ item.holding_days }} 天</small>
  </div>
  <dl class="asset-detail-facts">
    <div>
      <dt>分类</dt>
      <dd>{{ categoryName }}</dd>
    </div>
    <div>
      <dt>状态</dt>
      <dd>
        {{ assetStatuses[item.status]
        }}<template v-if="item.status_date"> · {{ item.status_date }}</template>
      </dd>
    </div>
    <div>
      <dt>购入日期</dt>
      <dd>{{ item.purchase_date }}</dd>
    </div>
    <div>
      <dt>购入单价与数量</dt>
      <dd>{{ amountText(item.unit_price) }} × {{ item.quantity }}</dd>
    </div>
    <div v-if="item.location">
      <dt>存放位置</dt>
      <dd>{{ item.location }}</dd>
    </div>
    <div v-if="item.tags.length">
      <dt>标签</dt>
      <dd>{{ item.tags.join('、') }}</dd>
    </div>
    <div v-if="item.note">
      <dt>备注</dt>
      <dd class="asset-note">{{ item.note }}</dd>
    </div>
  </dl>
  <div class="asset-detail-actions">
    <button type="button" :disabled="busy" @click="emit('edit')">编辑物件</button>
    <form @submit.prevent="emit('status', state)">
      <label
        ><span class="asset-status-label">持有状态</span
        ><select v-model="state" :disabled="busy">
          <option v-for="(label, value) in assetStatuses" :key="value" :value="value">
            {{ label }}
          </option>
        </select></label
      >
      <button type="submit" class="secondary" :disabled="busy || !nextStatus">更新状态</button>
    </form>
  </div>
  <details class="asset-detail-section">
    <summary>
      估值与贬值
      <span>{{ item.latest_valuation ? amountText(item.latest_valuation.amount) : '待估' }}</span>
    </summary>
    <template v-if="item.latest_valuation && item.depreciation">
      <p class="hint">最新估值日期 {{ item.latest_valuation.date }}。以下按购入至该估值日计算。</p>
      <dl class="asset-detail-facts">
        <div>
          <dt>累计贬值</dt>
          <dd>{{ amountText(item.depreciation.amount) }}</dd>
        </div>
        <div>
          <dt>贬值比例</dt>
          <dd>
            {{
              item.depreciation.percent === null ? '购入成本为零' : item.depreciation.percent + '%'
            }}
          </dd>
        </div>
        <div>
          <dt>日均贬值</dt>
          <dd>
            {{
              item.depreciation.daily_loss === null
                ? '购入与估值同日'
                : amountText(item.depreciation.daily_loss) + '/天'
            }}
          </dd>
        </div>
      </dl>
      <ul class="asset-valuation-list" aria-label="估值历史">
        <li v-for="value in item.valuations" :key="value.id">
          <span
            >{{ value.date }}<small v-if="value.note" class="subtext">{{ value.note }}</small></span
          >
          <strong>{{ amountText(value.amount) }}</strong>
        </li>
      </ul>
    </template>
    <form @submit.prevent="emit('valuation', { ...valuation })">
      <fieldset class="form-grid" :disabled="busy">
        <label
          >估值日期<input
            v-model="valuation.date"
            type="date"
            required
            :min="item.purchase_date"
            :max="item.status_date ?? day"
        /></label>
        <label
          >估值总额（CNY）<input
            v-model.trim="valuation.amount"
            inputmode="decimal"
            required
            maxlength="15"
            pattern="[0-9]+(\.[0-9]{1,2})?"
        /></label>
        <label class="wide">估值备注<input v-model="valuation.note" maxlength="2000" /></label>
        <div class="form-footer"><button type="submit">添加估值</button></div>
      </fieldset>
    </form>
  </details>
  <details
    v-if="item.history.some((event) => event.action === 'status')"
    class="asset-detail-section"
  >
    <summary>状态历史</summary>
    <ul class="asset-valuation-list">
      <template v-for="event in item.history" :key="event.id">
        <li v-if="event.action === 'status' && event.detail.before && event.detail.after">
          <time :datetime="event.created_at">{{
            new Date(event.created_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' })
          }}</time>
          <span
            >{{ assetStatuses[event.detail.before] }} →
            {{ assetStatuses[event.detail.after] }}</span
          >
        </li>
      </template>
    </ul>
  </details>
</template>

<style scoped>
.asset-detail-cost {
  display: grid;
  gap: 4px;
  background: var(--tint);
  color: var(--green);
  border-radius: 12px;
  padding: 16px;
  overflow-wrap: anywhere;
}
.asset-detail-cost strong {
  font-size: 27px;
  font-variant-numeric: tabular-nums;
}
.asset-detail-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.asset-detail-facts dt {
  color: var(--muted);
  font-size: 12px;
}
.asset-detail-facts dd {
  margin: 3px 0 0;
  overflow-wrap: anywhere;
}
.asset-note {
  white-space: pre-wrap;
}
.asset-detail-actions,
.asset-detail-actions form {
  display: flex;
  gap: 8px;
  align-items: end;
  flex-wrap: wrap;
}
.asset-status-label {
  font-size: 11px;
}
.asset-detail-actions button {
  margin: 0;
  width: auto;
}
.asset-detail-section {
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.asset-detail-section summary {
  cursor: pointer;
  font-weight: 650;
}
.asset-detail-section[open] summary {
  margin-bottom: 12px;
}
.asset-detail-section summary span {
  color: var(--muted);
  font-weight: 500;
  margin-left: 8px;
}
.asset-valuation-list {
  padding: 0;
  list-style: none;
}
.asset-valuation-list li {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin: 8px 0;
  overflow-wrap: anywhere;
}
</style>
