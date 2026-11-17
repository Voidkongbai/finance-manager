<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { auth, logout } from './composables/auth'
import { ledger, loadBooks, selectBook } from './composables/ledger'
import { readable, request } from './api/client'
import type { Ledger } from './types'
import AlertMessage from './components/AlertMessage.vue'
import ModalPanel from './components/ModalPanel.vue'
const route = useRoute(),
  router = useRouter(),
  newBook = ref(false),
  name = ref(''),
  currency = ref('CNY'),
  error = ref(''),
  creating = ref(false)
const links = [
  ['/', '◫', '财务概览'],
  ['/transactions', '↗', '流水记账'],
  ['/accounts', '▤', '资金账户'],
  ['/categories', '▦', '收支分类'],
  ['/excel', '⇄', '导入与导出'],
  ['/security', '◇', '个人安全'],
]
watch(
  () => auth.user?.id,
  async (id) => {
    newBook.value = false
    name.value = ''
    error.value = ''
    if (!id) {
      await router.replace('/login')
      return
    }
    try {
      await loadBooks()
    } catch (e) {
      error.value = readable(e)
    }
  },
  { immediate: true },
)
async function choose(event: Event) {
  error.value = ''
  try {
    await selectBook((event.target as HTMLSelectElement).value)
  } catch (e) {
    error.value = readable(e)
  }
}
async function createBook() {
  creating.value = true
  error.value = ''
  try {
    const b = await request<Ledger>('/api/ledgers', {
      method: 'POST',
      json: { name: name.value, currency: currency.value },
    })
    ledger.books.push(b)
    await selectBook(b.id)
    newBook.value = false
    name.value = ''
  } catch (e) {
    error.value = readable(e)
  } finally {
    creating.value = false
  }
}
async function exit() {
  try {
    await logout()
  } catch (e) {
    error.value = readable(e)
  }
}
</script>
<template>
  <div v-if="!auth.ready" class="empty-state">正在检查登录状态…</div>
  <RouterView v-else-if="!auth.user" />
  <div v-else class="shell">
    <aside class="sidebar">
      <RouterLink class="brand" to="/"
        ><span class="brand-icon">本</span
        ><span>账与本<small>把每一笔，记清楚。</small></span></RouterLink
      >
      <p class="nav-label">我的财务</p>
      <nav aria-label="主导航">
        <RouterLink
          v-for="[path, icon, title] in links"
          :key="path"
          :to="path"
          class="nav-button"
          :class="{ active: route.path === path }"
          ><span>{{ icon }}</span
          >{{ title }}</RouterLink
        >
      </nav>
      <div class="sidebar-note">
        <span class="dot"></span>私有账本<small>同一本账，清晰可追溯</small>
      </div>
    </aside>
    <main>
      <header class="topbar">
        <div>
          <p class="eyebrow">FINANCE / 个人财务</p>
          <h1>{{ route.meta.title }}</h1>
        </div>
        <div class="book-switch">
          <label for="ledger-select">当前账本</label
          ><select
            id="ledger-select"
            :value="ledger.id"
            :disabled="ledger.writing || ledger.loading || creating"
            @change="choose"
          >
            <option value="">{{ ledger.books.length ? '选择账本' : '尚无账本' }}</option>
            <option v-for="book in ledger.books" :key="book.id" :value="book.id">
              {{ book.name }} · {{ book.currency }}
            </option></select
          ><button
            id="new-ledger-button"
            class="secondary"
            :disabled="ledger.writing || ledger.loading || creating"
            @click="newBook = true"
          >
            新建账本
          </button>
        </div>
      </header>
      <div class="user-bar">
        <span
          >已登录：<strong id="current-user">{{ auth.user.username }}</strong></span
        >
        <div>
          <RouterLink to="/security" class="text-button">修改密码</RouterLink
          ><button
            id="logout-button"
            class="secondary"
            :disabled="auth.busy || ledger.writing || creating"
            @click="exit"
          >
            退出登录
          </button>
        </div>
      </div>
      <AlertMessage :message="error" />
      <div v-if="ledger.loading" class="hint" role="status">正在加载当前账本…</div>
      <section v-if="!ledger.id && route.path !== '/security'" class="empty-state">
        <span class="empty-symbol">＋</span>
        <h2>从第一本账开始</h2>
        <p>创建账本，再添加账户与分类。不会自动写入示例交易。</p>
        <button @click="newBook = true">创建账本</button>
      </section>
      <RouterView v-else :key="auth.user.id + ':' + ledger.id" />
      <footer>
        账与本 <span>·</span> 数据留在当前服务 <span>·</span>
        <a href="/docs" target="_blank" rel="noopener">API 文档</a>
      </footer>
    </main>
    <ModalPanel :open="newBook" title="创建账本" :busy="creating" @close="newBook = false"
      ><form id="ledger-form" @submit.prevent="createBook">
        <fieldset :disabled="creating">
          <label>账本名称<input v-model="name" name="name" required maxlength="100" /></label
          ><label
            >账本币种<select v-model="currency" name="currency">
              <option
                v-for="c in ['CNY', 'USD', 'EUR', 'GBP', 'HKD', 'SGD', 'AUD', 'CAD', 'CHF', 'NZD']"
                :key="c"
              >
                {{ c }}
              </option>
            </select></label
          >
          <p class="hint">新账本归当前用户所有；一账一种币种，暂不换汇。</p>
          <AlertMessage :message="error" /><button type="submit">
            {{ creating ? '创建中…' : '创建账本' }}
          </button>
        </fieldset>
      </form></ModalPanel
    >
  </div>
</template>
