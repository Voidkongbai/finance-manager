<script setup lang="ts">
import { auth } from '../composables/auth'
import { ledger } from '../composables/ledger'

defineEmits<{ signOut: [] }>()

const shortcuts = [
  ['/agent', '✦', 'AI 助手', '口语记账、对账补差与智能收支分析'],
  ['/recurring', '↻', '周期账单', '管理按月扣费项目'],
  ['/accounts', '▤', '资金账户', '查看资产和负债'],
  ['/assets', '◇', '实物资产', '查看持有物件和日均成本'],
  ['/categories', '⊞', '收支分类', '管理记账分类'],
  ['/excel', '⇄', '导入与导出', '预览、导入或下载 Excel'],
  ['/security', '⌾', '个人安全', '修改密码'],
]
</script>

<template>
  <section>
    <div class="panel profile-card">
      <span class="profile-mark" aria-hidden="true">{{
        auth.user?.username.slice(0, 1).toUpperCase()
      }}</span>
      <div>
        <h2 id="current-user">{{ auth.user?.username }}</h2>
        <p class="hint">当前登录账号</p>
      </div>
      <button
        id="logout-button"
        class="secondary"
        :disabled="auth.busy || ledger.writing"
        @click="$emit('signOut')"
      >
        {{ auth.busy ? '正在退出…' : '退出登录' }}
      </button>
    </div>
    <div class="shortcut-list">
      <RouterLink
        v-for="[path, icon, title, detail] in shortcuts"
        :key="path"
        :to="path"
        class="panel shortcut"
      >
        <span class="entry-icon" aria-hidden="true">{{ icon }}</span>
        <span
          ><strong>{{ title }}</strong
          ><span class="subtext">{{ detail }}</span></span
        >
        <span class="shortcut-arrow" aria-hidden="true">›</span>
      </RouterLink>
    </div>
  </section>
</template>
