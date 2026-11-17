<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { auth, changePassword } from '../composables/auth'
import { readable } from '../api/client'
import AlertMessage from '../components/AlertMessage.vue'
const old = ref(''),
  password = ref(''),
  confirmation = ref(''),
  busy = ref(false),
  error = ref('')
const router = useRouter()
async function submit() {
  error.value = ''
  if (password.value !== confirmation.value) {
    error.value = '两次新密码不一致'
    return
  }
  const before = old.value,
    after = password.value
  old.value = ''
  password.value = ''
  confirmation.value = ''
  busy.value = true
  try {
    await changePassword(before, after)
    await router.replace('/login')
  } catch (e) {
    error.value = readable(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section>
    <div class="section-heading">
      <div>
        <h2>个人安全</h2>
        <p>当前账号：{{ auth.user?.username }}。每次修改密码后，所有会话都会失效。</p>
      </div>
    </div>
    <article class="panel">
      <h2>修改密码</h2>
      <AlertMessage :message="error" />
      <form id="password-form" @submit.prevent="submit">
        <fieldset class="form-grid" :disabled="busy">
          <label
            >当前密码<input
              v-model="old"
              name="old_password"
              type="password"
              required
              maxlength="128"
              autocomplete="current-password" /></label
          ><label
            >新密码<input
              v-model="password"
              name="new_password"
              type="password"
              required
              minlength="12"
              maxlength="128"
              autocomplete="new-password"
            /><small>12–128个字符，支持中文和短语。</small></label
          ><label
            >确认新密码<input
              v-model="confirmation"
              name="confirmation"
              type="password"
              required
              minlength="12"
              maxlength="128"
              autocomplete="new-password"
          /></label>
          <div class="form-footer wide">
            <button>{{ busy ? '处理中…' : '修改并退出所有会话' }}</button>
          </div>
        </fieldset>
      </form>
    </article>
    <p class="hint">
      系统不开放注册或邮件找回。忘记密码时由本机管理员使用隐藏输入重设，重设及禁用均撤销旧会话。
    </p>
  </section>
</template>
