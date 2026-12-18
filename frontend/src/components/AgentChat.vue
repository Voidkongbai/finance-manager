<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  agent,
  cancelPendingAction,
  compactConversation,
  confirmPendingAction,
  formatTokenCount,
  loadAgent,
  openAgentSettings,
  retryLastMessage,
  sendMessage,
  stopStream,
  undoRecordedTransaction,
} from '../composables/agent'
import { currentBook } from '../composables/ledger'
import type { PendingActionCard } from '../types/agent'
import AlertMessage from './AlertMessage.vue'
import MarkdownBlocks from './MarkdownBlocks.vue'

const props = withDefaults(defineProps<{ compact?: boolean }>(), { compact: false })
const emit = defineEmits<{ close: [] }>()

const router = useRouter()
const draft = ref('')
const listRef = ref<HTMLDivElement>()
const inputRef = ref<HTMLTextAreaElement>()

const starterPrompts = [
  { label: '极简速记', text: '零钱通水果3元' },
  { label: '本月消费诊断', text: '帮我分析本月收支结构、Top 分类占比和较上月环比变化' },
  { label: '账户对账补差', text: '我想核对一下当前所有资金账户的账面余额，帮我列出来准备对账补差' },
  { label: '周期与资产盘点', text: '看看本月待扣的周期账单和我的实物资产日均成本' },
]

const configured = computed(() => Boolean(agent.config?.configured))
const contextRatio = computed(() =>
  Math.min(100, Math.round((agent.contextTokens / Math.max(1, agent.contextLimit)) * 100)),
)
const activeBookName = computed(() => currentBook()?.name || '')
const hasUnansweredTail = computed(() => {
  if (agent.streaming || !agent.messages.length) return false
  return agent.messages[agent.messages.length - 1].role === 'user'
})

function scrollBottom() {
  void nextTick(() => {
    const el = listRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

onMounted(() => {
  void loadAgent().then(scrollBottom)
})

watch(
  () => [
    agent.messages.length,
    agent.messages[agent.messages.length - 1]?.content,
    agent.messages[agent.messages.length - 1]?.error,
    agent.statusText,
  ],
  () => scrollBottom(),
)

async function submit() {
  if (!draft.value.trim() || agent.streaming) return
  if (!configured.value) {
    openAgentSettings('provider')
    return
  }
  const text = draft.value
  draft.value = ''
  await sendMessage(text)
}

function usePrompt(text: string) {
  if (!configured.value) {
    draft.value = text
    openAgentSettings('provider')
    return
  }
  draft.value = text
  void nextTick(() => inputRef.value?.focus())
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    void submit()
  }
}

function openFullPage() {
  emit('close')
  void router.push('/agent')
}

function isMultiRowDetails(card: PendingActionCard): boolean {
  return card.action_type === 'record_transactions' && (card.details?.length ?? 0) > 1
}

function displayPendingTitle(card: PendingActionCard): string {
  if (card.status === 'pending') return card.title
  return card.title.replace(/^待确认/, '')
}
</script>

<template>
  <section class="agent-shell" :class="{ 'agent-shell-compact': props.compact }">
    <header class="agent-toolbar">
      <div class="agent-toolbar-left">
        <button
          type="button"
          class="agent-model-pill"
          :class="{ ready: configured }"
          @click="openAgentSettings('provider')"
        >
          <span class="agent-dot" aria-hidden="true" />
          <span>{{ configured ? agent.config?.model : '未配置模型 · 点击设置' }}</span>
        </button>
        <button
          type="button"
          class="agent-ctx-pill"
          :class="{ warn: contextRatio >= 80 }"
          :title="`单会话上下文用量（超 ${formatTokenCount(agent.contextLimit)} 自动压缩）`"
          @click="openAgentSettings('context')"
        >
          {{ formatTokenCount(agent.contextTokens) }} / {{ formatTokenCount(agent.contextLimit) }}
        </button>
      </div>
      <div class="agent-toolbar-actions">
        <button
          type="button"
          class="text-button agent-tool-btn"
          :disabled="agent.streaming || agent.messages.length < 2"
          @click="compactConversation"
        >
          压缩
        </button>
        <button
          type="button"
          class="text-button agent-tool-btn"
          @click="openAgentSettings('provider')"
        >
          设置
        </button>
        <button
          v-if="props.compact"
          type="button"
          class="text-button agent-tool-btn"
          @click="openFullPage"
        >
          全屏
        </button>
        <button
          v-if="props.compact"
          type="button"
          class="text-button agent-tool-btn"
          aria-label="关闭助手抽屉"
          @click="$emit('close')"
        >
          ✕
        </button>
      </div>
    </header>

    <div v-if="!agent.loading && !configured" class="agent-setup-banner">
      <div>
        <strong>先在本地 .env 配置 LLM 供应商</strong>
        <p class="hint">
          请在项目根目录 <code>.env</code> 中填写 <code>LLM_BASE_URL</code>、<code
            >LLM_API_KEY</code
          >
          与 <code>LLM_MODEL</code>，保存后自动生效。
        </p>
      </div>
      <button type="button" @click="openAgentSettings('provider')">查看状态</button>
    </div>

    <AlertMessage :message="agent.error" />
    <p v-if="agent.notice" class="agent-notice" role="status">{{ agent.notice }}</p>

    <div ref="listRef" class="agent-messages" role="log" aria-live="polite">
      <div v-if="agent.loading && !agent.messages.length" class="hint agent-center-hint">
        正在加载会话记录…
      </div>

      <div v-else-if="!agent.messages.length" class="agent-empty">
        <div class="agent-empty-mark" aria-hidden="true">✦</div>
        <h2>账与本 · AI 财务助手</h2>
        <p class="hint">
          支持极简口语记账（自动容错匹配账户）、精确整数分收支分析、一键对账补差与周期账单管理。单会话超
          {{ formatTokenCount(agent.contextLimit) }} 自动摘要压缩。
        </p>
        <div class="agent-starters">
          <button
            v-for="item in starterPrompts"
            :key="item.label"
            type="button"
            class="secondary agent-starter"
            @click="usePrompt(item.text)"
          >
            <strong>{{ item.label }}</strong>
            <span>{{ item.text }}</span>
          </button>
        </div>
      </div>

      <template v-for="msg in agent.messages" :key="msg.id">
        <div v-if="msg.role === 'system_notice'" class="agent-divider">
          <span>✦ {{ msg.content }}</span>
        </div>

        <article
          v-else
          class="agent-msg"
          :class="[`agent-msg-${msg.role}`, { compacted: msg.compacted }]"
        >
          <div
            class="agent-bubble"
            :class="{ 'agent-bubble-with-cards': msg.cards.length > 0 || Boolean(msg.error) }"
          >
            <details v-if="msg.tool_steps.length" class="agent-tools-fold">
              <summary>
                <span>
                  已执行 {{ msg.tool_steps.length }} 步财务工具
                  <template v-if="msg.tool_steps.some((s) => s.running)">（进行中…）</template>
                </span>
              </summary>
              <ul class="agent-tool-list">
                <li v-for="(step, idx) in msg.tool_steps" :key="step.call_id || idx">
                  <span
                    class="agent-step-icon"
                    :class="{
                      running: step.running,
                      ok: !step.running && step.ok,
                      fail: !step.running && step.ok === false,
                    }"
                    aria-hidden="true"
                  >
                    {{ step.running ? '◌' : step.ok === false ? '!' : '✓' }}
                  </span>
                  <span>{{ step.label }}</span>
                </li>
              </ul>
            </details>

            <p v-if="msg.role === 'user'" class="agent-user-text">{{ msg.content }}</p>
            <template v-else>
              <MarkdownBlocks v-if="msg.content" :content="msg.content" />
              <p v-else-if="msg.streaming" class="hint">{{ agent.statusText || '思考中…' }}</p>
              <div v-if="msg.error" class="agent-msg-error" role="alert">
                <p class="agent-msg-error-text">{{ msg.error }}</p>
                <div class="agent-msg-error-actions">
                  <button
                    type="button"
                    class="agent-card-btn"
                    :disabled="agent.streaming"
                    @click="retryLastMessage"
                  >
                    重新发送
                  </button>
                  <button
                    type="button"
                    class="secondary agent-card-btn"
                    :disabled="agent.streaming"
                    @click="openAgentSettings('provider')"
                  >
                    切换模型
                  </button>
                </div>
              </div>
            </template>

            <!-- 结构化流水结果卡 & 待确认提案卡 -->
            <div v-if="msg.cards.length" class="agent-cards">
              <template v-for="(card, ci) in msg.cards" :key="ci">
                <div
                  v-if="card.type === 'transaction_recorded'"
                  class="agent-card agent-card-tx"
                  :data-kind="card.kind"
                  :data-status="card.status === 'void' ? 'cancelled' : 'executed'"
                  :class="{ voided: card.status === 'void' }"
                >
                  <div class="agent-card-head">
                    <div class="agent-card-summary">
                      <strong class="agent-card-title"
                        >{{ card.ledger_name }} · {{ card.kind_label }}</strong
                      >
                      <strong class="agent-card-amount amount"
                        >{{ card.currency }} {{ card.amount }}</strong
                      >
                      <span
                        class="agent-status-tag"
                        :class="card.status === 'void' ? 'cancelled' : 'executed'"
                      >
                        {{ card.status === 'void' ? '已撤销' : '已入账' }}
                      </span>
                    </div>
                    <div v-if="card.status !== 'void'" class="agent-card-actions">
                      <button
                        type="button"
                        class="secondary agent-card-btn"
                        :disabled="agent.undoBusyId === card.transaction_id"
                        @click="undoRecordedTransaction(card.ledger_id, card.transaction_id)"
                      >
                        {{ agent.undoBusyId === card.transaction_id ? '撤销中…' : '一键撤销' }}
                      </button>
                      <RouterLink
                        to="/transactions"
                        class="text-button agent-card-link"
                        @click="$emit('close')"
                      >
                        查看流水 ›
                      </RouterLink>
                    </div>
                  </div>
                  <div class="agent-card-inline-meta">
                    <span>{{ card.date }}</span>
                    <span v-if="card.category_name">{{ card.category_name }}</span>
                    <span v-if="card.account_text">{{ card.account_text }}</span>
                    <span v-if="card.memo">{{ card.memo }}</span>
                  </div>
                </div>

                <div
                  v-else-if="card.type === 'pending_action'"
                  class="agent-card agent-card-pending"
                  :data-status="card.status"
                >
                  <div class="agent-card-head">
                    <div class="agent-card-summary">
                      <strong class="agent-card-title">{{ displayPendingTitle(card) }}</strong>
                      <span v-if="card.subtitle" class="agent-card-subtitle">{{
                        card.subtitle
                      }}</span>
                      <span class="agent-status-tag" :class="card.status">
                        {{
                          card.status === 'pending'
                            ? '待确认'
                            : card.status === 'executed'
                              ? '已执行'
                              : card.status === 'expired'
                                ? '已过期'
                                : '已取消'
                        }}
                      </span>
                    </div>
                    <div v-if="card.status === 'pending'" class="agent-card-actions">
                      <button
                        type="button"
                        class="agent-card-btn"
                        :disabled="agent.actionBusyId === card.action_id"
                        @click="confirmPendingAction(card.action_id)"
                      >
                        {{ agent.actionBusyId === card.action_id ? '执行中…' : '确认执行' }}
                      </button>
                      <button
                        type="button"
                        class="secondary agent-card-btn"
                        :disabled="agent.actionBusyId === card.action_id"
                        @click="cancelPendingAction(card.action_id)"
                      >
                        取消
                      </button>
                    </div>
                  </div>
                  <ul
                    v-if="card.details?.length && isMultiRowDetails(card)"
                    class="agent-card-details"
                  >
                    <li v-for="(line, li) in card.details" :key="li">{{ line }}</li>
                  </ul>
                  <div v-else-if="card.details?.length" class="agent-card-inline-meta">
                    <span v-for="(line, li) in card.details" :key="li">{{ line }}</span>
                  </div>
                </div>
              </template>
            </div>
          </div>
        </article>
      </template>

      <article v-if="hasUnansweredTail" class="agent-msg agent-msg-assistant">
        <div class="agent-bubble agent-bubble-with-cards">
          <div class="agent-msg-error" role="alert">
            <p class="agent-msg-error-text">上一条消息未收到模型回复，请重试或切换模型。</p>
            <div class="agent-msg-error-actions">
              <button
                type="button"
                class="agent-card-btn"
                :disabled="agent.streaming"
                @click="retryLastMessage"
              >
                重新发送
              </button>
              <button
                type="button"
                class="secondary agent-card-btn"
                :disabled="agent.streaming"
                @click="openAgentSettings('provider')"
              >
                切换模型
              </button>
            </div>
          </div>
        </div>
      </article>
    </div>

    <form class="agent-composer" @submit.prevent="submit">
      <div class="agent-composer-meta">
        <span v-if="activeBookName" class="hint">当前账本：{{ activeBookName }}</span>
        <span v-else class="hint">未选账本（可跨账本查询或让助手新建账本）</span>
        <span v-if="agent.statusText" class="agent-live-status">{{ agent.statusText }}</span>
      </div>
      <div class="agent-composer-row">
        <div class="agent-input-wrap" :data-replicated-value="draft">
          <textarea
            ref="inputRef"
            v-model="draft"
            name="agent_prompt"
            rows="1"
            aria-label="输入消息"
            :disabled="agent.streaming"
            @keydown="onKeydown"
          />
        </div>
        <button
          v-if="agent.streaming"
          type="button"
          class="secondary agent-send-btn"
          @click="stopStream"
        >
          停止
        </button>
        <button v-else type="submit" class="agent-send-btn" :disabled="!draft.trim()">发送</button>
      </div>
    </form>
  </section>
</template>
