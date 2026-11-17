<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { auth, login } from '../composables/auth'
import AlertMessage from '../components/AlertMessage.vue'
const username = ref(''),
  password = ref('')
const router = useRouter()
async function submit() {
  const secret = password.value
  password.value = ''
  try {
    await login(username.value, secret)
    await router.replace('/')
  } catch {
    /* 错误由会话状态安全呈现，不记录凭据 */
  }
}
</script>
<template>
  <section class="login-screen">
    <div class="login-card">
      <div class="brand login-brand">
        <span class="brand-icon">本</span><span>账与本<small>把每一笔，记清楚。</small></span>
      </div>
      <h1>登录你的账本</h1>
      <p class="hint">每位用户拥有独立账本，登录后才能查看财务数据。</p>
      <AlertMessage :message="auth.message" />
      <form id="login-form" @submit.prevent="submit">
        <fieldset :disabled="auth.busy">
          <label
            >用户名<input
              v-model="username"
              name="username"
              required
              maxlength="64"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false" /></label
          ><label
            >密码<input
              v-model="password"
              name="password"
              type="password"
              required
              maxlength="128"
              autocomplete="current-password" /></label
          ><button type="submit">{{ auth.busy ? '正在登录…' : '登录' }}</button>
        </fieldset>
      </form>
      <p class="hint login-help">
        没有账号？按 README 在本机终端安全创建。系统不开放注册，也没有默认密码。
      </p>
    </div>
  </section>
</template>
