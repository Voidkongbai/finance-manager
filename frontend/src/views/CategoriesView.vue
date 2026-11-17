<script setup lang="ts">
import { ref } from 'vue'
import { ledger, bookRequest, mutate, refresh } from '../composables/ledger'
import { reserve } from '../api/idempotency'
import { readable } from '../api/client'
import AlertMessage from '../components/AlertMessage.vue'
const name = ref(''),
  kind = ref<'income' | 'expense'>('expense'),
  error = ref(''),
  notice = ref('')
async function submit() {
  error.value = ''
  notice.value = ''
  const payload = { name: name.value, kind: kind.value }
  try {
    await mutate(async (c) => {
      const pending = reserve(c.id, 'category', payload)
      await bookRequest(
        '/categories',
        { method: 'POST', json: { ...payload, external_key: pending.key } },
        c,
      )
      pending.confirm()
      name.value = ''
      await refresh()
      notice.value = '分类已添加。'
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
        <h2>让每一笔有归属</h2>
        <p>收入与支出独立分类，退款沿用原支出分类。</p>
      </div>
    </div>
    <AlertMessage :message="error" /><AlertMessage :message="notice" success />
    <div class="two-columns">
      <article v-for="type in ['income', 'expense'] as const" :key="type" class="panel">
        <h2>{{ type === 'income' ? '收入分类' : '支出分类' }}</h2>
        <ul :id="type + '-categories'" class="category-list">
          <li
            v-for="category in ledger.categories.filter((c) => c.kind === type)"
            :key="category.id"
          >
            {{ category.name }}
          </li>
          <p v-if="!ledger.categories.some((c) => c.kind === type)" class="hint">暂无分类</p>
        </ul>
      </article>
    </div>
    <article class="panel">
      <h2>添加分类</h2>
      <form id="category-form" @submit.prevent="submit">
        <fieldset class="form-grid" :disabled="ledger.writing || ledger.loading">
          <label>分类名称<input v-model="name" name="name" required maxlength="100" /></label
          ><label
            >分类类型<select v-model="kind" name="kind">
              <option value="expense">支出</option>
              <option value="income">收入</option>
            </select></label
          >
          <div class="form-footer wide">
            <button>{{ ledger.writing ? '处理中…' : '添加分类' }}</button>
          </div>
        </fieldset>
      </form>
    </article>
  </section>
</template>
