<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { readable } from '../api/client'
import {
  addMemory,
  agent,
  clearStoredKey,
  compactConversation,
  deleteCustomSkill,
  deleteMemory,
  fetchProviderModels,
  formatTokenCount,
  loadMemories,
  loadSkills,
  resetConversation,
  saveConfig,
  saveCustomSkill,
  testProviderConnection,
} from '../composables/agent'
import type { AgentSkill, ApiFormat, MemoryCategory, WriteMode } from '../types/agent'
import AlertMessage from './AlertMessage.vue'
import ModalPanel from './ModalPanel.vue'

const baseUrl = ref('')
const apiFormat = ref<ApiFormat>('auto')
const model = ref('')
const apiKey = ref('')
const useProxy = ref(false)
const writeMode = ref<WriteMode>('smart')
const contextLimitK = ref(200)
const limitPresetsK = [64, 100, 128, 200, 400]

const availableModels = ref<string[]>([])
const saving = ref(false)
const fetchingModels = ref(false)
const testing = ref(false)
const modalError = ref('')
const modalNotice = ref('')

// 长期记忆表单
const memCategory = ref<MemoryCategory>('habit')
const memContent = ref('')
const memBusy = ref(false)

// 自定义 Skill 表单
const editingSkillId = ref('')
const skillName = ref('')
const skillDesc = ref('')
const skillInstructions = ref('')
const skillEnabled = ref(true)
const skillBusy = ref(false)
const expandedSkillId = ref('')

const memoryCategoryLabels: Record<MemoryCategory, string> = {
  habit: '记账习惯',
  mapping: '分类/账户映射',
  budget: '预算目标',
  note: '其他偏好',
}

const contextPercent = computed(() =>
  Math.min(100, Math.round((agent.contextTokens / Math.max(1, agent.contextLimit)) * 100)),
)

function syncFromConfig() {
  const cfg = agent.config
  if (!cfg) return
  baseUrl.value = cfg.base_url
  apiFormat.value = cfg.api_format
  model.value = cfg.model
  apiKey.value = ''
  useProxy.value = cfg.use_proxy
  writeMode.value = cfg.write_mode
  contextLimitK.value = Math.max(
    16,
    Math.min(1000, Math.round((cfg.context_limit || 200000) / 1000)),
  )
}

watch(
  () => agent.settingsOpen,
  (open) => {
    if (open) {
      modalError.value = ''
      modalNotice.value = ''
      syncFromConfig()
      if (agent.settingsTab === 'memories') void loadMemories().catch(() => {})
      if (agent.settingsTab === 'skills') void loadSkills().catch(() => {})
    }
  },
)

watch(
  () => agent.config,
  () => {
    if (agent.settingsOpen) syncFromConfig()
  },
)

function switchTab(tab: 'provider' | 'context' | 'memories' | 'skills') {
  agent.settingsTab = tab
  modalError.value = ''
  modalNotice.value = ''
  if (tab === 'memories') void loadMemories().catch((e) => (modalError.value = readable(e)))
  if (tab === 'skills') void loadSkills().catch((e) => (modalError.value = readable(e)))
}

async function onFetchModels() {
  modalError.value = ''
  modalNotice.value = ''
  fetchingModels.value = true
  try {
    const res = await fetchProviderModels({
      base_url: baseUrl.value,
      api_format: apiFormat.value,
      api_key: apiKey.value || undefined,
      use_proxy: useProxy.value,
    })
    availableModels.value = res.models
    if (res.models.length && !model.value.trim()) model.value = res.models[0]
    modalNotice.value = `已拉取 ${res.models.length} 个可用模型（识别协议：${res.detected_format}）。`
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    fetchingModels.value = false
  }
}

async function onTestConnection() {
  modalError.value = ''
  modalNotice.value = ''
  testing.value = true
  try {
    const res = await testProviderConnection({
      base_url: baseUrl.value,
      api_format: apiFormat.value,
      model: model.value,
      api_key: apiKey.value || undefined,
      use_proxy: useProxy.value,
    })
    modalNotice.value = `连接成功！模型 ${res.model}（${res.detected_format}）已响应。`
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    testing.value = false
  }
}

async function onSaveProvider() {
  modalError.value = ''
  modalNotice.value = ''
  saving.value = true
  try {
    await saveConfig({
      base_url: baseUrl.value,
      api_format: apiFormat.value,
      model: model.value,
      api_key: apiKey.value || undefined,
      use_proxy: useProxy.value,
      write_mode: writeMode.value,
      context_limit:
        Math.max(16, Math.min(1000, Math.round(Number(contextLimitK.value) || 200))) * 1000,
    })
    apiKey.value = ''
    modalNotice.value = '供应商配置已加密保存（API Key 仅服务端 AES-256-GCM 密文存储）。'
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    saving.value = false
  }
}

async function onClearKey() {
  modalError.value = ''
  modalNotice.value = ''
  saving.value = true
  try {
    await clearStoredKey()
    apiKey.value = ''
    modalNotice.value = '已清除服务端保存的 API Key。'
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    saving.value = false
  }
}

async function onCompact() {
  modalError.value = ''
  modalNotice.value = ''
  await compactConversation()
  if (agent.error) modalError.value = agent.error
  else modalNotice.value = agent.notice
}

async function onResetSession() {
  modalError.value = ''
  modalNotice.value = ''
  try {
    await resetConversation()
    modalNotice.value = agent.notice
  } catch (e) {
    modalError.value = readable(e)
  }
}

async function onAddMemory() {
  if (!memContent.value.trim()) return
  modalError.value = ''
  modalNotice.value = ''
  memBusy.value = true
  try {
    await addMemory(memCategory.value, memContent.value)
    memContent.value = ''
    modalNotice.value = '长期记忆已保存，后续 200k 压缩也不会丢失。'
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    memBusy.value = false
  }
}

async function onDeleteMemory(id: string) {
  modalError.value = ''
  try {
    await deleteMemory(id)
  } catch (e) {
    modalError.value = readable(e)
  }
}

function startEditSkill(skill: AgentSkill) {
  editingSkillId.value = skill.id
  skillName.value = skill.name
  skillDesc.value = skill.description
  skillInstructions.value = skill.instructions
  skillEnabled.value = skill.enabled
}

function resetSkillForm() {
  editingSkillId.value = ''
  skillName.value = ''
  skillDesc.value = ''
  skillInstructions.value = ''
  skillEnabled.value = true
}

async function onSaveSkill() {
  modalError.value = ''
  modalNotice.value = ''
  skillBusy.value = true
  try {
    await saveCustomSkill(
      {
        name: skillName.value.trim(),
        description: skillDesc.value.trim(),
        instructions: skillInstructions.value.trim(),
        enabled: skillEnabled.value,
      },
      editingSkillId.value || undefined,
    )
    modalNotice.value = editingSkillId.value ? '自定义 Skill 已更新。' : '自定义 Skill 已创建。'
    resetSkillForm()
  } catch (e) {
    modalError.value = readable(e)
  } finally {
    skillBusy.value = false
  }
}

async function onDeleteSkill(id: string) {
  modalError.value = ''
  try {
    await deleteCustomSkill(id)
    if (editingSkillId.value === id) resetSkillForm()
    modalNotice.value = '自定义 Skill 已删除。'
  } catch (e) {
    modalError.value = readable(e)
  }
}
</script>

<template>
  <ModalPanel
    :open="agent.settingsOpen"
    title="AI 助手配置中心"
    :busy="saving || testing || fetchingModels"
    @close="agent.settingsOpen = false"
  >
    <div class="agent-settings">
      <div class="switch-group agent-tabs" role="tablist" aria-label="助手设置分类">
        <button
          type="button"
          role="tab"
          :aria-selected="agent.settingsTab === 'provider'"
          :class="{ active: agent.settingsTab === 'provider' }"
          @click="switchTab('provider')"
        >
          模型供应商
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="agent.settingsTab === 'context'"
          :class="{ active: agent.settingsTab === 'context' }"
          @click="switchTab('context')"
        >
          上下文
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="agent.settingsTab === 'memories'"
          :class="{ active: agent.settingsTab === 'memories' }"
          @click="switchTab('memories')"
        >
          长期记忆
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="agent.settingsTab === 'skills'"
          :class="{ active: agent.settingsTab === 'skills' }"
          @click="switchTab('skills')"
        >
          Skills
        </button>
      </div>

      <AlertMessage :message="modalError" />
      <p v-if="modalNotice" class="agent-notice" role="status">{{ modalNotice }}</p>

      <!-- Tab 1: 供应商配置 -->
      <form
        v-if="agent.settingsTab === 'provider'"
        id="agent-provider-form"
        class="agent-form"
        @submit.prevent="onSaveProvider"
      >
        <div class="agent-section">
          <div class="agent-field">
            <div class="agent-field-head">
              <label for="agent-base-url">接口地址</label>
              <span class="agent-field-sub">Base URL</span>
            </div>
            <input
              id="agent-base-url"
              v-model.trim="baseUrl"
              name="base_url"
              type="url"
              required
              placeholder="https://api.deepseek.com/v1 或 https://api.anthropic.com"
            />
          </div>

          <div class="agent-field">
            <div class="agent-field-head">
              <label for="agent-api-key">API Key</label>
              <span v-if="agent.config?.has_key" class="agent-key-badge">
                已加密 · {{ agent.config.key_hint }}
              </span>
              <span v-else class="agent-field-sub">AES-256-GCM 单向加密</span>
            </div>
            <div class="agent-inline-row">
              <input
                id="agent-api-key"
                v-model="apiKey"
                name="api_key"
                type="password"
                autocomplete="off"
                :placeholder="
                  agent.config?.has_key
                    ? '留空沿用已保存密钥，或输入新密钥覆盖'
                    : '输入 sk-... 密钥'
                "
              />
              <button
                v-if="agent.config?.has_key"
                type="button"
                class="secondary agent-nowrap-btn"
                :disabled="saving"
                @click="onClearKey"
              >
                清除
              </button>
            </div>
          </div>

          <div class="agent-two-col">
            <div class="agent-field">
              <div class="agent-field-head">
                <label for="agent-model-input">模型名称</label>
                <span class="agent-field-sub">Model</span>
              </div>
              <input
                id="agent-model-input"
                v-model.trim="model"
                name="model"
                list="agent-model-options"
                placeholder="如 deepseek-chat"
              />
              <datalist id="agent-model-options">
                <option v-for="m in availableModels" :key="m" :value="m" />
              </datalist>
            </div>
            <div class="agent-field">
              <div class="agent-field-head">
                <label for="agent-api-format">接口协议</label>
              </div>
              <select id="agent-api-format" v-model="apiFormat" name="api_format">
                <option value="auto">自动识别（推荐）</option>
                <option value="openai">OpenAI 兼容</option>
                <option value="anthropic">Anthropic</option>
              </select>
            </div>
          </div>

          <div v-if="availableModels.length" class="agent-model-chips">
            <button
              v-for="m in availableModels.slice(0, 12)"
              :key="m"
              type="button"
              class="agent-chip"
              :class="{ active: model === m }"
              @click="model = m"
            >
              {{ m }}
            </button>
          </div>
        </div>

        <div class="agent-section">
          <div class="agent-field">
            <div class="agent-field-head">
              <label for="agent-write-mode">写操作安全模式</label>
            </div>
            <select id="agent-write-mode" v-model="writeMode" name="write_mode">
              <option value="smart">智能分级（推荐：单笔直记，批量/补差先确认）</option>
              <option value="confirm_all">严格确认（所有写操作均先确认）</option>
              <option value="auto_all">全自动执行（直接落库并记审计）</option>
            </select>
          </div>

          <div class="agent-field">
            <div class="agent-field-head">
              <label for="agent-limit-k">自动压缩阈值</label>
              <span class="agent-field-sub">
                {{ (Math.round(Number(contextLimitK) || 200) * 1000).toLocaleString() }} Tokens
              </span>
            </div>
            <div class="agent-limit-bar">
              <div class="agent-unit-input">
                <input
                  id="agent-limit-k"
                  v-model.number="contextLimitK"
                  name="context_limit_k"
                  type="number"
                  min="16"
                  max="1000"
                  step="1"
                  required
                />
                <span class="agent-unit-suffix">k</span>
              </div>
              <div class="agent-preset-group" role="group" aria-label="快捷阈值预设">
                <button
                  v-for="k in limitPresetsK"
                  :key="k"
                  type="button"
                  class="agent-chip"
                  :class="{ active: contextLimitK === k }"
                  @click="contextLimitK = k"
                >
                  {{ k }}k
                </button>
              </div>
            </div>
          </div>

          <label class="agent-checkbox agent-proxy-toggle">
            <input v-model="useProxy" type="checkbox" name="use_proxy" />
            <span>启用服务端代理</span>
            <code v-if="agent.config?.proxy_default" class="agent-proxy-addr">
              {{ agent.config.proxy_default }}
            </code>
          </label>
        </div>

        <p class="agent-sec-note">
          密钥由服务端独立主密钥加密保存且永不回显；更换接口域名时须重新输入密钥。
        </p>

        <div class="agent-form-actions agent-form-footer">
          <div class="agent-footer-left">
            <button
              type="button"
              class="secondary agent-nowrap-btn"
              :disabled="fetchingModels"
              @click="onFetchModels"
            >
              {{ fetchingModels ? '拉取中…' : '拉取模型' }}
            </button>
            <button
              type="button"
              class="secondary agent-nowrap-btn"
              :disabled="testing"
              @click="onTestConnection"
            >
              {{ testing ? '测试中…' : '测试连接' }}
            </button>
          </div>
          <button type="submit" class="agent-nowrap-btn" :disabled="saving">
            {{ saving ? '保存中…' : '保存配置' }}
          </button>
        </div>
      </form>

      <!-- Tab 2: 单会话上下文与 200k 压缩 -->
      <div v-else-if="agent.settingsTab === 'context'" class="agent-context-pane">
        <div class="agent-ctx-card">
          <div class="agent-ctx-head">
            <strong>单会话上下文窗口</strong>
            <span class="amount">
              {{ formatTokenCount(agent.contextTokens) }} /
              {{ formatTokenCount(agent.contextLimit) }} （{{ contextPercent }}%）
            </span>
          </div>
          <progress class="agent-ctx-bar" :value="agent.contextTokens" :max="agent.contextLimit" />
          <p class="hint">
            全局仅保留 1 个持久会话。上下文超过
            <strong>{{ formatTokenCount(agent.contextLimit) }}</strong>
            Tokens 时会自动浓缩早期历史为结构化摘要并保留最近 6 轮原文，已累计压缩
            <strong>{{ agent.compactionCount }}</strong> 次（可在「模型供应商」页签调整阈值）。
          </p>
          <div class="agent-form-actions">
            <button type="button" class="secondary" @click="onCompact">立即压缩上下文</button>
            <button type="button" class="danger-button" @click="onResetSession">
              清空会话历史
            </button>
          </div>
        </div>

        <div v-if="agent.summary" class="agent-summary-box">
          <strong>当前历史压缩摘要</strong>
          <pre class="agent-summary-text">{{ agent.summary }}</pre>
        </div>
      </div>

      <!-- Tab 3: 长期记忆 -->
      <div v-else-if="agent.settingsTab === 'memories'" class="agent-mem-pane">
        <p class="hint">长期记忆会独立注入每次对话，即使上下文多次压缩也永不遗忘（最多 50 条）。</p>
        <form class="agent-mem-form" @submit.prevent="onAddMemory">
          <select v-model="memCategory" aria-label="记忆类型">
            <option value="habit">记账习惯</option>
            <option value="mapping">分类/账户映射</option>
            <option value="budget">预算目标</option>
            <option value="note">其他偏好</option>
          </select>
          <input
            v-model.trim="memContent"
            required
            maxlength="300"
            placeholder="例：瑞幸默认记入日常账本-餐饮，走招行信用卡"
          />
          <button type="submit" :disabled="memBusy">添加</button>
        </form>
        <ul v-if="agent.memories.length" class="agent-item-list">
          <li v-for="m in agent.memories" :key="m.id" class="agent-list-row">
            <div>
              <span class="agent-tag">{{ memoryCategoryLabels[m.category] || m.category }}</span>
              <span class="agent-list-text">{{ m.content }}</span>
            </div>
            <button type="button" class="text-button" @click="onDeleteMemory(m.id)">删除</button>
          </li>
        </ul>
        <p v-else class="hint">还没有长期记忆。你也可以直接在对话里让助手记住你的偏好。</p>
      </div>

      <!-- Tab 4: Skills 管理 -->
      <div v-else class="agent-skill-pane">
        <p class="hint">
          内置 6 个财务专业 Skills 由助手按需动态加载；你也可以创建自定义 Skill 扩展专属记账或分析
          SOP。
        </p>
        <ul class="agent-item-list">
          <li v-for="s in agent.skills" :key="s.id" class="agent-skill-row">
            <div class="agent-skill-head">
              <div>
                <strong>{{ s.title }}</strong>
                <code class="agent-skill-slug">{{ s.name }}</code>
                <span class="agent-tag" :class="{ muted: !s.enabled }">
                  {{ s.builtin ? '内置' : s.enabled ? '自定义' : '已停用' }}
                </span>
              </div>
              <div class="agent-skill-ops">
                <button
                  type="button"
                  class="text-button"
                  @click="expandedSkillId = expandedSkillId === s.id ? '' : s.id"
                >
                  {{ expandedSkillId === s.id ? '收起' : '查看' }}
                </button>
                <button
                  v-if="!s.builtin"
                  type="button"
                  class="text-button"
                  @click="startEditSkill(s)"
                >
                  编辑
                </button>
                <button
                  v-if="!s.builtin"
                  type="button"
                  class="text-button"
                  @click="onDeleteSkill(s.id)"
                >
                  删除
                </button>
              </div>
            </div>
            <p class="subtext">{{ s.description }}</p>
            <pre v-if="expandedSkillId === s.id" class="agent-summary-text">{{
              s.instructions
            }}</pre>
          </li>
        </ul>

        <form class="agent-form agent-skill-editor" @submit.prevent="onSaveSkill">
          <strong>{{ editingSkillId ? '编辑自定义 Skill' : '新建自定义 Skill' }}</strong>
          <div class="agent-two-col">
            <label>
              Skill 名称
              <input
                v-model.trim="skillName"
                required
                maxlength="60"
                placeholder="如 monthly-review"
              />
            </label>
            <label class="agent-checkbox agent-checkbox-inline">
              <input v-model="skillEnabled" type="checkbox" />
              <span>启用该 Skill</span>
            </label>
          </div>
          <label>
            触发场景描述（供助手决定何时加载）
            <input
              v-model.trim="skillDesc"
              required
              maxlength="300"
              placeholder="如：当用户说复盘本月咖啡奶茶消费时加载"
            />
          </label>
          <label>
            详细 SOP 指令
            <textarea
              v-model="skillInstructions"
              rows="4"
              required
              maxlength="12000"
              placeholder="写清楚该场景下的分析口径、输出格式或记账规则…"
            />
          </label>
          <div class="agent-form-actions">
            <button v-if="editingSkillId" type="button" class="secondary" @click="resetSkillForm">
              取消编辑
            </button>
            <button type="submit" :disabled="skillBusy">
              {{ skillBusy ? '保存中…' : editingSkillId ? '保存修改' : '创建 Skill' }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </ModalPanel>
</template>
