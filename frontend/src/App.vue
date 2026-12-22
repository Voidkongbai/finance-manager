<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { auth, logout } from './composables/auth'
import { agent } from './composables/agent'
import { currentBook, ensureStats, ledger, loadBooks, selectBook } from './composables/ledger'
import { prefetchCommonViews } from './router'
import { readable, request } from './api/client'
import { applyAppUpdate, dismissAppUpdate, swUpdateAvailable } from './utils/sw'
import type { Ledger } from './types'
import AgentDrawer from './components/AgentDrawer.vue'
import AgentSettingsModal from './components/AgentSettingsModal.vue'
import AlertMessage from './components/AlertMessage.vue'
import BrandLogo from './components/BrandLogo.vue'
import ModalPanel from './components/ModalPanel.vue'
const route = useRoute(),
  router = useRouter(),
  newBook = ref(false),
  pickingBook = ref(false),
  name = ref(''),
  currency = ref('CNY'),
  error = ref(''),
  createError = ref(''),
  creating = ref(false),
  pageTitle = ref<HTMLHeadingElement>()
const linkGroups = [
  [
    '日常记账',
    [
      ['/', '◫', '账本概览'],
      ['/agent', '✦', 'AI 助手'],
      ['/transactions', '≡', '流水账单'],
      ['/calendar', '▦', '记账日历'],
      ['/recurring', '↻', '周期账单'],
    ],
  ],
  [
    '统计与资产',
    [
      ['/statistics', '▥', '收支统计'],
      ['/accounts', '▤', '资金账户'],
      ['/assets', '◇', '实物资产'],
    ],
  ],
  [
    '账本管理',
    [
      ['/categories', '⊞', '收支分类'],
      ['/excel', '⇄', '导入与导出'],
      ['/security', '⌾', '个人安全'],
    ],
  ],
] as const
const mobileLinks = [
  ['/', '◫', '账本'],
  ['/calendar', '▦', '日历'],
  ['/record', '+', '记一笔'],
  ['/statistics', '▥', '统计'],
  ['/more', '◎', '我的'],
] as const
const mobileRoot = computed(() => {
  if (
    ['/accounts', '/assets', '/categories', '/excel', '/security', '/recurring', '/agent'].includes(
      route.path,
    )
  )
    return '/more'
  return route.path === '/transactions' ? '/' : route.path
})
const accountPage = computed(() => ['/assets', '/security', '/more', '/agent'].includes(route.path))
watch(
  () => auth.user?.id,
  async (id) => {
    pickingBook.value = false
    newBook.value = false
    name.value = ''
    error.value = ''
    createError.value = ''
    if (!id) {
      if (auth.ready) await router.replace('/login')
      return
    }
    if (typeof window !== 'undefined') {
      const idle = (window as Window & { requestIdleCallback?: (cb: () => void) => number })
        .requestIdleCallback
      if (typeof idle === 'function') idle(() => prefetchCommonViews())
      else setTimeout(() => prefetchCommonViews(), 900)
    }
    if (ledger.hydrated || auth.syncing) return
    try {
      await loadBooks()
    } catch (e) {
      error.value = readable(e)
    }
  },
  { immediate: true },
)
watch(
  () => [route.path, ledger.id, Boolean(ledger.stats)],
  ([path, id, hasStats]) => {
    if (id && !hasStats && (path === '/' || path === '/statistics')) {
      void ensureStats()
    }
  },
  { immediate: true },
)
async function choose(id: string) {
  if (!id && ledger.books.length) return
  error.value = ''
  try {
    pickingBook.value = false
    if (id !== ledger.id) await selectBook(id)
  } catch (e) {
    error.value = readable(e)
  }
}
function openBookCreation() {
  pickingBook.value = false
  createError.value = ''
  name.value = ''
  newBook.value = true
}
function closeBookCreation() {
  newBook.value = false
  createError.value = ''
}
async function createBook() {
  creating.value = true
  createError.value = ''
  try {
    const b = await request<Ledger>('/api/ledgers', {
      method: 'POST',
      json: { name: name.value.trim(), currency: currency.value },
    })
    ledger.books.push(b)
    await selectBook(b.id)
    newBook.value = false
    name.value = ''
  } catch (e) {
    createError.value = readable(e)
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
  <div v-if="!auth.ready" class="empty-state" role="status">正在检查登录状态…</div>
  <RouterView v-else-if="!auth.user" />
  <div v-else class="shell">
    <a href="#page-title" class="skip-link" @click.prevent="pageTitle?.focus()">跳到主内容</a>
    <aside class="sidebar">
      <RouterLink class="brand" to="/"
        ><span class="brand-icon"><BrandLogo /></span><span>账与本</span></RouterLink
      >
      <RouterLink to="/record" class="button-link sidebar-record"
        ><span aria-hidden="true">＋</span> 记一笔</RouterLink
      >
      <nav aria-label="主导航">
        <div v-for="[label, links] in linkGroups" :key="label" class="nav-group">
          <p class="nav-label">{{ label }}</p>
          <RouterLink
            v-for="[path, icon, title] in links"
            :key="path"
            :to="path"
            class="nav-button"
          >
            <span aria-hidden="true">{{ icon }}</span>{{ title }}
          </RouterLink>
        </div>
      </nav>
      <div class="sidebar-note">
        <RouterLink to="/more" class="nav-button"
          ><span class="profile-initial" aria-hidden="true">{{
            auth.user.username.slice(0, 1).toUpperCase()
          }}</span>
          <span class="sidebar-user"
            ><strong :id="route.path === '/more' ? undefined : 'current-user'">{{
              auth.user.username
            }}</strong
            ><small>我的</small></span
          ></RouterLink
        >
        <button
          v-if="route.path !== '/more'"
          id="logout-button"
          class="text-button sidebar-signout"
          type="button"
          :disabled="auth.busy || ledger.writing || creating"
          @click="exit"
        >
          {{ auth.busy ? '正在退出…' : '退出登录' }}
        </button>
      </div>
    </aside>
    <main>
      <header class="topbar">
        <div>
          <RouterLink class="mobile-brand" to="/">账与本</RouterLink>
          <h1 id="page-title" ref="pageTitle" tabindex="-1">{{ route.meta.title }}</h1>
        </div>
        <div v-if="route.path !== '/assets'" class="book-switch">
          <label for="ledger-select">当前账本</label
          ><select
            id="ledger-select"
            :value="ledger.id"
            :disabled="ledger.writing || ledger.loading || creating"
            @change="choose(($event.target as HTMLSelectElement).value)"
          >
            <option value="" :disabled="ledger.books.length > 0">
              {{ ledger.books.length ? '选择账本' : '尚无账本' }}
            </option>
            <option v-for="book in ledger.books" :key="book.id" :value="book.id">
              {{ book.name }} · {{ book.currency }}
            </option></select
          ><button
            id="new-ledger-button"
            class="secondary"
            :disabled="ledger.writing || ledger.loading || creating"
            @click="openBookCreation"
          >
            新建账本
          </button>
        </div>
        <div class="topbar-mobile-actions">
          <RouterLink
            v-if="route.path !== '/agent'"
            to="/agent"
            class="secondary mobile-agent-link"
            aria-label="打开 AI 助手"
          >
            <span aria-hidden="true">✦</span><span>助手</span>
          </RouterLink>
          <button
            type="button"
            v-if="route.path !== '/assets'"
            class="secondary mobile-book"
            aria-haspopup="dialog"
            :aria-label="currentBook() ? '切换账本 · ' + currentBook()?.name : '选择账本'"
            :disabled="ledger.writing || ledger.loading || creating"
            @click="pickingBook = true"
          >
            <span>{{ currentBook()?.name || '选择账本' }}</span>
          </button>
        </div>
      </header>

      <AlertMessage :message="error" />
      <div
        v-if="swUpdateAvailable && !agent.streaming && !ledger.writing"
        class="app-update-banner"
        role="status"
      >
        <span>发现新版本界面，刷新后立即生效</span>
        <div class="app-update-actions">
          <button type="button" class="secondary app-update-btn" @click="dismissAppUpdate">
            稍后
          </button>
          <button type="button" class="app-update-btn" @click="applyAppUpdate">立即刷新</button>
        </div>
      </div>
      <div v-if="ledger.loading && !accountPage" class="hint" role="status">正在加载当前账本…</div>
      <section v-if="!ledger.loading && !ledger.id && !accountPage" class="empty-state">
        <h2>从第一本账开始</h2>
        <p>创建账本后，可添加账户、分类和流水。</p>
        <button @click="openBookCreation">创建账本</button>
      </section>
      <RouterView v-else-if="ledger.id || accountPage" v-slot="{ Component }">
        <component
          :is="Component"
          :key="
            auth.user.id +
            ':' +
            (accountPage ? '' : ledger.id) +
            (route.path === '/agent' ? '' : ':' + agent.dataVersion)
          "
          @sign-out="exit"
        />
      </RouterView>
      <footer>
        <a href="/docs" target="_blank" rel="noopener">API 文档</a>
      </footer>
    </main>
    <button
      v-if="route.path !== '/agent'"
      type="button"
      class="agent-fab"
      :aria-expanded="agent.drawerOpen"
      @click="agent.drawerOpen = !agent.drawerOpen"
    >
      <span aria-hidden="true">✦</span><span>AI 助手</span>
    </button>
    <AgentDrawer />
    <AgentSettingsModal />
    <nav class="mobile-nav" aria-label="移动端导航">
      <RouterLink
        v-for="[path, icon, label] in mobileLinks"
        :key="path"
        :to="path"
        :class="{ 'mobile-record': path === '/record', active: mobileRoot === path }"
        :aria-current="mobileRoot === path ? 'page' : undefined"
      >
        <span class="mobile-nav-icon" aria-hidden="true">{{ icon }}</span><span>{{ label }}</span>
      </RouterLink>
    </nav>
    <ModalPanel :open="pickingBook" title="切换账本" @close="pickingBook = false">
      <ul class="ledger-picker">
        <li v-for="book in ledger.books" :key="book.id">
          <button
            type="button"
            class="secondary"
            :aria-current="book.id === ledger.id ? 'true' : undefined"
            @click="choose(book.id)"
          >
            <span class="entry-icon" aria-hidden="true">▤</span
            ><span class="ledger-picker-name"
              >{{ book.name }}<small>{{ book.currency }}</small></span
            >
            <span v-if="book.id === ledger.id" class="current-book">当前</span>
          </button>
        </li>
      </ul>
      <button type="button" class="picker-create" @click="openBookCreation">＋ 新建账本</button>
    </ModalPanel>
    <ModalPanel :open="newBook" title="创建账本" :busy="creating" @close="closeBookCreation"
      ><form id="ledger-form" @submit.prevent="createBook">
        <fieldset :disabled="creating">
          <label>账本名称<input v-model.trim="name" name="name" required maxlength="100" /></label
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
          <AlertMessage :message="createError" /><button type="submit">
            {{ creating ? '创建中…' : '创建账本' }}
          </button>
        </fieldset>
      </form></ModalPanel
    >
  </div>
</template>
