<script setup lang="ts">
import { ref } from 'vue'
import { ledger, bookRequest, currentBook, mutate, refresh } from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import { accountNames, type AccountType } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
const name = ref(''),
  type = ref<AccountType>('bank'),
  opening = ref('0.00'),
  error = ref(''),
  notice = ref('')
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
    <div class="section-heading">
      <div>
        <h2>资金各有去处</h2>
        <p>资产为正，信用卡欠款为负。开户余额不计收入。</p>
      </div>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <div id="account-cards" class="account-cards">
      <article v-for="a in ledger.balances?.items" :key="a.id" class="account-card">
        <h3>{{ a.name }}</h3>
        <span class="subtext">{{ accountNames[a.type] }}</span><strong
          >{{ a.balance }} {{ currentBook()?.currency }}</strong
        >
        <p class="hint">开户余额 {{ a.opening_balance }}</p>
      </article>
      <p v-if="!ledger.accounts.length" class="hint">还没有资金账户，先添加一个吧。</p>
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
