<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { auth, login } from '../composables/auth'
import AlertMessage from '../components/AlertMessage.vue'
import BrandLogo from '../components/BrandLogo.vue'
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
    <div class="panel login-card">
      <div class="brand login-brand">
        <span class="brand-icon"><BrandLogo /></span><span>账与本</span>
      </div>
      <h1>登录账本</h1>
      <AlertMessage :message="auth.message" />
      <form id="login-form" @submit.prevent="submit">
        <fieldset :disabled="auth.busy">
          <label
            >用户名<input
              v-model.trim="username"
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
      <p class="hint login-help">账号由管理员在本机创建。</p>
    </div>
  </section>
</template>
