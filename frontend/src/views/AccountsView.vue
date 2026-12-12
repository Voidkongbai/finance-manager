<script setup lang="ts">
import { computed, ref } from 'vue'
import { ledger, bookRequest, currentBook, mutate, refresh } from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { accountNames, type AccountType } from '../types'
import { accountLabels, cents, money } from '../utils/finance'
import AlertMessage from '../components/AlertMessage.vue'
const name = ref(''),
  type = ref<AccountType>('bank'),
  opening = ref('0.00'),
  error = ref(''),
  notice = ref('')
const accountIcons: Record<AccountType, string> = {
  cash: '◉',
  bank: '▤',
  credit: '▣',
  other: '◈',
}
const currencies = computed(() =>
  (ledger.globalBalances?.groups ?? []).map((group) => ({
    ...group,
    labels: accountLabels(group.items),
    sections: [
      { name: '资金账户', rows: group.items.filter((account) => account.type !== 'credit') },
      { name: '信用账户', rows: group.items.filter((account) => account.type === 'credit') },
    ].filter((section) => section.rows.length),
  })),
)
async function submit() {
  error.value = ''
  notice.value = ''
  const payload = { name: name.value, type: type.value, opening_balance: opening.value }
  try {
    await mutate(async (c) => {
      const pending = reserve(c.id, 'account', payload)
      await bookRequest(
        '/accounts',
        { method: 'POST', json: { ...payload, external_key: pending.key } },
        c,
      )
      pending.confirm()
      name.value = ''
      opening.value = '0.00'
      await refresh()
      notice.value = '账户已添加，可用于所有同币种账本。'
    })
  } catch (e) {
    error.value = readable(e)
  }
}
</script>
<template>
  <section>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <div id="account-cards">
      <section
        v-for="group in currencies"
        :key="group.currency"
        :aria-label="group.currency + ' 账户'"
      >
        <div class="summary-hero assets-hero">
          <div class="summary-main">
            <p class="summary-label">
              全局账户净额 <span>{{ group.currency }}</span>
            </p>
            <strong class="hero-number">{{ money(group.net_balance) }}</strong>
          </div>
          <div class="summary-period summary-totals">
            <div>
              <span>资产余额</span><strong>{{ money(group.assets) }}</strong>
            </div>
            <div>
              <span>负债余额</span><strong>{{ money(group.liabilities) }}</strong>
            </div>
          </div>
        </div>
        <div class="two-columns account-sections">
          <article v-for="section in group.sections" :key="section.name" class="panel">
            <h2>{{ section.name }}</h2>
            <ul class="asset-list">
              <li v-for="account in section.rows" :key="account.id" class="account-card">
                <span class="entry-icon" :data-account-type="account.type" aria-hidden="true">{{
                  accountIcons[account.type]
                }}</span>
                <div>
                  <h3>{{ group.labels.get(account.id) }}</h3>
                  <span class="subtext"
                    >{{ accountNames[account.type] }} · 开户余额
                    {{ money(account.opening_balance) }}</span
                  >
                </div>
                <strong :class="{ 'expense-text': cents(account.balance) < 0n }">{{
                  money(account.balance)
                }}</strong>
              </li>
            </ul>
          </article>
        </div>
      </section>
      <p v-if="ledger.globalBalances && !currencies.length" class="empty-state">暂无资金账户。</p>
    </div>
    <article class="panel">
      <h2>添加资金账户 · {{ currentBook()?.currency }}</h2>
      <form id="account-form" @submit.prevent="submit">
        <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
          <label
            >账户名称<input
              v-model.trim="name"
              name="name"
              required
              maxlength="100"
              placeholder="例如：日常银行卡" /></label
          ><label
            >账户类型<select v-model="type" name="type">
              <option v-for="(label, value) in accountNames" :key="value" :value="value">
                {{ label }}
              </option>
            </select></label
          ><label
            >开户余额<input
              v-model.trim="opening"
              name="opening_balance"
              inputmode="decimal"
              type="text"
              required
              maxlength="16"
            /><small>信用卡欠款填写负数，例如 -200.00</small></label
          >
          <div class="form-footer">
            <button>{{ ledger.writing ? '处理中…' : '添加账户' }}</button>
          </div>
        </fieldset>
      </form>
    </article>
  </section>
</template>
