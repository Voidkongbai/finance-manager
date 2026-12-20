<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { readable, request } from '../api/client'
import { auth, changePassword } from '../composables/auth'
import { ledger } from '../composables/ledger'
import AlertMessage from '../components/AlertMessage.vue'

interface ShortcutTokenItem {
  id: string
  name: string
  default_ledger_id: string | null
  default_ledger_name: string
  created_at: string
  last_used_at: string | null
  revoked_at: number | null
  active: boolean
}

interface ShortcutTokenCreated extends ShortcutTokenItem {
  token: string
}

const old = ref(''),
  password = ref(''),
  confirmation = ref(''),
  busy = ref(false),
  error = ref('')
const router = useRouter()

const tokens = ref<ShortcutTokenItem[]>([])
const tokensLoading = ref(false)
const tokenBusy = ref(false)
const tokenError = ref('')
const tokenNotice = ref('')
const tokenName = ref('我的 iPhone')
const defaultLedgerId = ref('')
const createdToken = ref<ShortcutTokenCreated | null>(null)
const copiedKey = ref('')
const confirmRevokeId = ref('')

const endpointUrl = computed(() => {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `${origin}/api/shortcut/bookkeep`
})

function formatIsoTime(raw: string | null): string {
  if (!raw) return '尚未使用'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

async function loadTokens() {
  tokensLoading.value = true
  tokenError.value = ''
  try {
    const res = await request<{ items: ShortcutTokenItem[] }>('/api/auth/shortcut-tokens')
    tokens.value = res.items
  } catch (e) {
    tokenError.value = readable(e)
  } finally {
    tokensLoading.value = false
  }
}

onMounted(() => {
  if (ledger.id) defaultLedgerId.value = ledger.id
  void loadTokens()
})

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

async function createShortcutToken() {
  tokenError.value = ''
  tokenNotice.value = ''
  const name = tokenName.value.trim()
  if (!name) {
    tokenError.value = '请填写令牌名称（如：我的 iPhone）'
    return
  }
  tokenBusy.value = true
  try {
    const created = await request<ShortcutTokenCreated>('/api/auth/shortcut-tokens', {
      method: 'POST',
      json: {
        name,
        default_ledger_id: defaultLedgerId.value || null,
      },
    })
    createdToken.value = created
    tokenNotice.value = '已生成新的快捷指令令牌，请立即复制保存。'
    await loadTokens()
  } catch (e) {
    tokenError.value = readable(e)
  } finally {
    tokenBusy.value = false
  }
}

async function revokeShortcutToken(id: string) {
  tokenError.value = ''
  tokenNotice.value = ''
  tokenBusy.value = true
  try {
    await request(`/api/auth/shortcut-tokens/${encodeURIComponent(id)}`, { method: 'DELETE' })
    confirmRevokeId.value = ''
    if (createdToken.value?.id === id) createdToken.value = null
    tokenNotice.value = '已吊销该快捷指令令牌。'
    await loadTokens()
  } catch (e) {
    tokenError.value = readable(e)
  } finally {
    tokenBusy.value = false
  }
}

async function copyText(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 2000)
  } catch {
    tokenError.value = '浏览器未授予剪贴板权限，请手动选中复制'
  }
}
</script>
<template>
  <section class="security-stack">
    <article class="panel security-panel">
      <h2>修改密码</h2>
      <p class="hint">
        当前账号 {{ auth.user?.username }}。修改密码后，所有会话与快捷指令令牌都会退出失效。
      </p>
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

    <article class="panel security-panel">
      <h2>iPhone 快捷指令联动</h2>
      <p class="hint">
        签发专用最小权限令牌（仅限调用快捷指令识图记账与 10
        分钟内撤销）。单笔清晰截图将直接入账；多笔、疑似重复或存疑截图会自动生成待确认卡片到「AI
        助手」。
      </p>

      <AlertMessage :message="tokenError" />
      <p v-if="tokenNotice" class="agent-notice" role="status">{{ tokenNotice }}</p>

      <form id="shortcut-token-form" @submit.prevent="createShortcutToken">
        <fieldset class="form-grid" :disabled="tokenBusy">
          <label
            >设备 / 用途名称<input
              v-model="tokenName"
              name="shortcut_token_name"
              type="text"
              required
              maxlength="60"
              placeholder="如：我的 iPhone 17"
          /></label>
          <label
            >默认入账账本<select v-model="defaultLedgerId" name="shortcut_default_ledger">
              <option value="">自动使用第一个账本</option>
              <option v-for="book in ledger.books" :key="book.id" :value="book.id">
                {{ book.name }} · {{ book.currency }}
              </option>
            </select></label
          >
          <div class="form-footer wide">
            <button type="submit">{{ tokenBusy ? '生成中…' : '生成快捷指令令牌' }}</button>
          </div>
        </fieldset>
      </form>

      <div v-if="createdToken" class="shortcut-secret-box" role="region" aria-label="新生成令牌">
        <div class="shortcut-secret-head">
          <strong>明文令牌仅展示这一次，请立即复制保存到快捷指令</strong>
          <button
            type="button"
            class="text-button"
            aria-label="关闭令牌提示"
            @click="createdToken = null"
          >
            关闭
          </button>
        </div>
        <div class="shortcut-kv">
          <span class="shortcut-kv-label">接口地址（POST 表单）</span>
          <div class="shortcut-kv-row">
            <code class="shortcut-code">{{ endpointUrl }}</code>
            <button
              type="button"
              class="secondary agent-card-btn"
              @click="copyText('url', endpointUrl)"
            >
              {{ copiedKey === 'url' ? '已复制' : '复制地址' }}
            </button>
          </div>
        </div>
        <div class="shortcut-kv">
          <span class="shortcut-kv-label">Authorization 请求头值</span>
          <div class="shortcut-kv-row">
            <code class="shortcut-code">Bearer {{ createdToken.token }}</code>
            <button
              type="button"
              class="agent-card-btn"
              @click="copyText('bearer', `Bearer ${createdToken.token}`)"
            >
              {{ copiedKey === 'bearer' ? '已复制' : '复制请求头' }}
            </button>
          </div>
        </div>
      </div>

      <div class="shortcut-tokens-section">
        <div class="shortcut-section-head">
          <h3>已签发令牌</h3>
          <span class="hint">{{ tokens.filter((t) => t.active).length }} 个有效</span>
        </div>
        <p v-if="tokensLoading && !tokens.length" class="hint">正在加载令牌列表…</p>
        <p v-else-if="!tokens.length" class="hint">暂无快捷指令令牌，可先在上方生成一个。</p>
        <ul v-else class="shortcut-token-list">
          <li
            v-for="item in tokens"
            :key="item.id"
            class="shortcut-token-item"
            :class="{ revoked: !item.active }"
          >
            <div class="shortcut-token-info">
              <div class="shortcut-token-title">
                <strong>{{ item.name }}</strong>
                <span class="agent-status-tag" :class="item.active ? 'executed' : 'cancelled'">
                  {{ item.active ? '有效' : '已吊销' }}
                </span>
              </div>
              <div class="agent-card-inline-meta">
                <span>默认账本：{{ item.default_ledger_name || '自动选用' }}</span>
                <span>创建于 {{ formatIsoTime(item.created_at) }}</span>
                <span>最近使用：{{ formatIsoTime(item.last_used_at) }}</span>
              </div>
            </div>
            <div v-if="item.active" class="shortcut-token-actions">
              <template v-if="confirmRevokeId === item.id">
                <button
                  type="button"
                  class="danger agent-card-btn"
                  :disabled="tokenBusy"
                  @click="revokeShortcutToken(item.id)"
                >
                  确认吊销
                </button>
                <button
                  type="button"
                  class="secondary agent-card-btn"
                  :disabled="tokenBusy"
                  @click="confirmRevokeId = ''"
                >
                  取消
                </button>
              </template>
              <button
                v-else
                type="button"
                class="secondary agent-card-btn"
                :disabled="tokenBusy"
                @click="confirmRevokeId = item.id"
              >
                吊销
              </button>
            </div>
          </li>
        </ul>
      </div>

      <details class="shortcut-guide">
        <summary>iPhone 快捷指令 6 步配置教程（双击背面一键识图记账）</summary>
        <ol class="shortcut-guide-steps">
          <li>打开 iPhone「快捷指令」App，新建快捷指令（如命名为「一键识图记账」）。</li>
          <li>
            添加操作
            <strong>截屏</strong
            >（若通过操作按钮弹出「快捷指令文件夹」触发，请先在「截屏」前面加一步
            <strong>等待 1 秒</strong>，让浮层完全收起后再截屏）。
          </li>
          <li>
            添加操作 <strong>调整图像大小</strong>：宽度设为
            <code>1080</code>，高度选「自动高度」；再添加 <strong>转换图像</strong>：格式选
            <code>JPEG</code>，点开右侧小箭头把质量调至约 <code>75%</code>，关闭「保留元数据」。
          </li>
          <li>
            添加操作 <strong>获取 URL 内容</strong>：URL 填
            <code>{{ endpointUrl }}</code>，点开右侧小箭头将方法选为
            <code>POST</code>；在「头部」添加键 <code>Authorization</code>、值填上方复制的
            <code>Bearer fm_shortcut_v1_...</code>；「请求体」选
            <strong>表单</strong>，添加新字段并选择类型「文件」，键填
            <code>image</code>，值选上一步的「转换后的图像」。
          </li>
          <li>
            添加两次 <strong>获取字典值</strong>（均设置为「在 <strong>URL 的内容</strong> 中获取 …
            的 <strong>值</strong>」），键分别填 <code>summary</code> 与 <code>detail</code>。
          </li>
          <li>
            添加操作 <strong>显示通知</strong>，点开右侧小箭头：正文（<code>显示 […] 通知</code
            >）通过「选择变量」填入
            <code>detail</code> 对应的「字典值」，「标题」通过「选择变量」填入
            <code>summary</code>
            对应的「字典值」（不要直接手打英文单词），「附件」若自动填入请点「清除」留空。最后在「设置
            → 辅助功能 → 触控 → 轻点背面」将该快捷指令绑定到「轻点两下」或操作按钮。
          </li>
        </ol>
      </details>
    </article>

    <p class="hint">
      系统不开放注册或邮件找回。忘记密码时由本机管理员使用隐藏输入重设，重设及禁用均撤销旧会话与快捷指令令牌。
    </p>
  </section>
</template>
