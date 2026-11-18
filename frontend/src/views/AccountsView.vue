<script setup lang="ts">
import { computed, ref } from 'vue'
import { ledger, bookRequest, currentBook, mutate, refresh } from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { accountNames, type AccountType } from '../types'
import { cents, decimal, money } from '../utils/finance'
import AlertMessage from '../components/AlertMessage.vue'
const name = ref(''),
  type = ref<AccountType>('bank'),
  opening = ref('0.00'),
  error = ref(''),
  notice = ref('')
const groups = computed(() => {
  const accounts = ledger.balances?.items ?? []
  return [
    { name: '资金账户', rows: accounts.filter((account) => account.type !== 'credit') },
    { name: '信用账户', rows: accounts.filter((account) => account.type === 'credit') },
  ].filter((group) => group.rows.length)
})
const totals = computed(() => {
  let assets = 0n
  let liabilities = 0n
  for (const account of ledger.balances?.items ?? []) {
    const balance = cents(account.balance)
    if (balance > 0n) assets += balance
    if (balance < 0n) liabilities -= balance
  }
  return { assets: money(decimal(assets)), liabilities: money(decimal(liabilities)) }
})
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
      notice.value = '账户已添加，开户余额不计收入。'
    })
  } catch (e) {
    error.value = readable(e)
  }
}
</script>
<template>
  <section>
    <div class="summary-hero assets-hero">
      <div class="summary-main">
        <p class="summary-label">
          账户净额 <span>{{ currentBook()?.currency }}</span>
        </p>
        <strong class="hero-number">{{ money(ledger.balances?.net_balance ?? '—') }}</strong>
      </div>
      <div class="summary-period summary-totals">
        <div>
          <span>资产余额</span><strong>{{ totals.assets }}</strong>
        </div>
        <div>
          <span>负债余额</span><strong>{{ totals.liabilities }}</strong>
        </div>
      </div>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <div id="account-cards">
      <article v-for="group in groups" :key="group.name" class="panel">
        <h2>{{ group.name }}</h2>
        <ul class="asset-list">
          <li v-for="account in group.rows" :key="account.id" class="account-card">
            <span class="entry-icon" aria-hidden="true">{{
              account.type === 'cash' ? '◉' : '▤'
            }}</span>
            <div>
              <h3>{{ account.name }}</h3>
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
      <p v-if="!ledger.accounts.length" class="hint">暂无资金账户。</p>
    </div>
    <article class="panel">
      <h2>添加资金账户</h2>
      <form id="account-form" @submit.prevent="submit">
        <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
          <label
            >账户名称<input
              v-model="name"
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
              v-model="opening"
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
