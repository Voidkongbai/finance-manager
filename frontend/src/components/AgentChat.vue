<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  agent,
  cancelPendingAction,
  compactConversation,
  confirmPendingAction,
  formatReasoningEffort,
  formatTokenCount,
  loadAgent,
  loadOlderMessages,
  openAgentSettings,
  retryLastMessage,
  sendMessage,
  setReasoningEffort,
  stopStream,
  undoRecordedTransaction,
} from '../composables/agent'
import { readable } from '../api/client'
import { auth } from '../composables/auth'
import { currentBook } from '../composables/ledger'
import type { AgentImage, PendingActionCard, ReasoningEffort } from '../types/agent'
import { MAX_AGENT_IMAGES, imageDataUrl, prepareAgentImage } from '../utils/agent-images'
import AlertMessage from './AlertMessage.vue'
import MarkdownBlocks from './MarkdownBlocks.vue'

const props = withDefaults(defineProps<{ compact?: boolean }>(), { compact: false })
const emit = defineEmits<{ close: [] }>()

const router = useRouter()
const draft = ref('')
const pendingImages = ref<AgentImage[]>([])
const imageError = ref('')
const imageBusy = ref(false)
const dragOver = ref(false)
let dragDepth = 0
let suppressAutoScroll = false
let smoothLockUntil = 0
const BOTTOM_THRESHOLD_PX = 80
const showScrollBottom = ref(false)
const previewSrc = ref('')
const previewAlt = ref('')
const listRef = ref<HTMLDivElement>()
const inputRef = ref<HTMLTextAreaElement>()
const fileInputRef = ref<HTMLInputElement>()
const previewDialogRef = ref<HTMLDialogElement>()
const effortMenuRef = ref<HTMLDivElement>()
const effortMenuOpen = ref(false)
const effortSaving = ref(false)

const starterPrompts = [
  { label: '极简速记', text: '零钱通水果3元' },
  { label: '识图记账', text: '帮我识别这张账单截图并记账' },
  { label: '本月消费诊断', text: '帮我分析本月收支结构、Top 分类占比和较上月环比变化' },
  { label: '账户对账补差', text: '我想核对一下当前所有资金账户的账面余额，帮我列出来准备对账补差' },
]

const configured = computed(() => Boolean(agent.config?.configured))
const canSend = computed(
  () =>
    !agent.streaming &&
    !imageBusy.value &&
    Boolean(draft.value.trim() || pendingImages.value.length),
)
const contextRatio = computed(() =>
  Math.min(100, Math.round((agent.contextTokens / Math.max(1, agent.contextLimit)) * 100)),
)
const activeBookName = computed(() => currentBook()?.name || '')
const effectiveEffort = computed<ReasoningEffort>(() => agent.config?.reasoning_effort || '')
const effortOverride = computed<ReasoningEffort>(
  () => agent.config?.reasoning_effort_override || '',
)
const defaultEffort = computed<ReasoningEffort>(() => agent.config?.default_reasoning_effort || '')
const effortButtonLabel = computed(() => `思考：${formatReasoningEffort(effectiveEffort.value)}`)
const effortButtonTitle = computed(() => {
  const effectiveLabel = formatReasoningEffort(effectiveEffort.value)
  if (effortOverride.value) {
    return `模型思考强度：${effectiveLabel}（已手动指定）`
  }
  if (defaultEffort.value) {
    return `模型思考强度：${effectiveLabel}（跟随 .env 默认）`
  }
  return '模型思考强度：跟随默认（.env 未指定时由模型决定）'
})
const effortOptions = computed<
  Array<{ value: ReasoningEffort; label: string; badge?: string; desc: string }>
>(() => [
  {
    value: '',
    label: '跟随 .env 默认',
    badge: defaultEffort.value ? `当前：${formatReasoningEffort(defaultEffort.value)}` : '模型默认',
    desc: defaultEffort.value
      ? `自动沿用本地 .env 配置（${defaultEffort.value}）`
      : '不传思考强度参数，由上游模型自行决定',
  },
  {
    value: 'none',
    label: '关闭思考',
    desc: '跳过深度思考，适合简单口语速记、响应最快',
  },
  {
    value: 'low',
    label: '低强度',
    desc: '轻量思考，兼顾响应速度与记账准确性',
  },
  {
    value: 'medium',
    label: '中强度',
    desc: '均衡推理，适合常规对账与收支分析',
  },
  {
    value: 'high',
    label: '高强度',
    desc: '深度思考，适合复杂消费诊断与长期规划',
  },
])
const hasUnansweredTail = computed(() => {
  if (agent.streaming || !agent.messages.length) return false
  return agent.messages[agent.messages.length - 1].role === 'user'
})

function updateScrollState() {
  const el = listRef.value
  if (!el || !agent.messages.length) {
    showScrollBottom.value = false
    return
  }
  const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
  if (distanceFromBottom <= BOTTOM_THRESHOLD_PX) {
    smoothLockUntil = 0
    showScrollBottom.value = false
    return
  }
  if (Date.now() < smoothLockUntil) return
  showScrollBottom.value = true
}

function scrollBottom(force = false) {
  if (!force && showScrollBottom.value) return
  void nextTick(() => {
    const el = listRef.value
    if (el) el.scrollTop = el.scrollHeight
    showScrollBottom.value = false
  })
}

function jumpToBottom() {
  const el = listRef.value
  if (!el) return
  showScrollBottom.value = false
  smoothLockUntil = Date.now() + 400
  if (typeof el.scrollTo === 'function') {
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  } else {
    el.scrollTop = el.scrollHeight
  }
}

function onOutsideEffortClick(event: PointerEvent) {
  if (!effortMenuOpen.value) return
  const target = event.target as Node | null
  if (target && effortMenuRef.value?.contains(target)) return
  effortMenuOpen.value = false
}

function onEffortKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && effortMenuOpen.value) {
    effortMenuOpen.value = false
  }
}

function toggleEffortMenu() {
  if (!agent.config || agent.streaming || effortSaving.value) return
  effortMenuOpen.value = !effortMenuOpen.value
}

async function selectEffort(value: ReasoningEffort) {
  effortMenuOpen.value = false
  if (!agent.config || effortSaving.value || value === effortOverride.value) return
  effortSaving.value = true
  agent.error = ''
  try {
    await setReasoningEffort(value)
  } catch (e) {
    agent.error = readable(e)
  } finally {
    effortSaving.value = false
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onOutsideEffortClick)
  document.addEventListener('keydown', onEffortKeydown)
  void loadAgent().then(() => scrollBottom(true))
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutsideEffortClick)
  document.removeEventListener('keydown', onEffortKeydown)
})

watch(
  () => [
    agent.messages.length,
    agent.messages[agent.messages.length - 1]?.content,
    agent.messages[agent.messages.length - 1]?.error,
    agent.statusText,
  ],
  () => {
    if (!agent.messages.length) {
      showScrollBottom.value = false
      return
    }
    if (!suppressAutoScroll) scrollBottom(false)
  },
)

async function onLoadOlder() {
  const el = listRef.value
  const prevHeight = el?.scrollHeight ?? 0
  const prevTop = el?.scrollTop ?? 0
  suppressAutoScroll = true
  try {
    const loaded = await loadOlderMessages()
    if (loaded && el) {
      await nextTick()
      el.scrollTop = prevTop + (el.scrollHeight - prevHeight)
      updateScrollState()
    }
  } finally {
    await nextTick()
    suppressAutoScroll = false
  }
}

async function addImageFiles(files: FileList | File[]) {
  const list = Array.from(files)
  if (!list.length) return
  imageError.value = ''
  const remaining = MAX_AGENT_IMAGES - pendingImages.value.length
  if (remaining <= 0) {
    imageError.value = `单条消息最多上传 ${MAX_AGENT_IMAGES} 张图片`
    return
  }
  const toProcess = list.slice(0, remaining)
  if (list.length > remaining) {
    imageError.value = `单条消息最多上传 ${MAX_AGENT_IMAGES} 张图片，已选取前 ${remaining} 张`
  }
  imageBusy.value = true
  try {
    for (const file of toProcess) {
      const prepared = await prepareAgentImage(file)
      pendingImages.value.push(prepared)
    }
  } catch (err) {
    imageError.value = err instanceof Error ? err.message : '图片处理失败，请重试'
  } finally {
    imageBusy.value = false
  }
}

function triggerFilePicker() {
  if (agent.streaming || imageBusy.value || pendingImages.value.length >= MAX_AGENT_IMAGES) return
  fileInputRef.value?.click()
}

async function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files?.length) {
    await addImageFiles(input.files)
  }
  input.value = ''
}

function removePendingImage(index: number) {
  pendingImages.value.splice(index, 1)
  imageError.value = ''
}

async function onPaste(event: ClipboardEvent) {
  const items = event.clipboardData?.items
  if (!items?.length) return
  const imageFiles: File[] = []
  for (const item of Array.from(items)) {
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const file = item.getAsFile()
      if (file) imageFiles.push(file)
    }
  }
  if (!imageFiles.length) return
  event.preventDefault()
  await addImageFiles(imageFiles)
}

function hasFileTransfer(event: DragEvent): boolean {
  return Boolean(
    event.dataTransfer?.types && Array.from(event.dataTransfer.types).includes('Files'),
  )
}

function onDragEnter(event: DragEvent) {
  if (!hasFileTransfer(event)) return
  dragDepth++
  dragOver.value = true
}

function onDragOver(event: DragEvent) {
  if (!hasFileTransfer(event)) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
}

function onDragLeave(event: DragEvent) {
  if (!hasFileTransfer(event)) return
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) dragOver.value = false
}

async function onDrop(event: DragEvent) {
  dragDepth = 0
  dragOver.value = false
  const files = event.dataTransfer?.files
  if (!files?.length) return
  const imgs = Array.from(files).filter(
    (f) => f.type.startsWith('image/') || /\.(jpe?g|png|webp|gif)$/i.test(f.name),
  )
  if (!imgs.length) return
  event.preventDefault()
  await addImageFiles(imgs)
}

function openImagePreview(img: AgentImage) {
  previewSrc.value = imageDataUrl(img)
  previewAlt.value = img.name || '已上传图片'
  void nextTick(() => {
    const dlg = previewDialogRef.value
    if (dlg && !dlg.open) dlg.showModal()
  })
}

function closeImagePreview() {
  previewDialogRef.value?.close()
  previewSrc.value = ''
  previewAlt.value = ''
}

function onPreviewBackdropClick(event: MouseEvent) {
  if (event.target === previewDialogRef.value) closeImagePreview()
}

async function submit() {
  if (!canSend.value) return
  if (!configured.value) {
    openAgentSettings('provider')
    return
  }
  const text = draft.value
  const imgs = [...pendingImages.value]
  draft.value = ''
  pendingImages.value = []
  imageError.value = ''
  showScrollBottom.value = false
  scrollBottom(true)
  await sendMessage(text, imgs)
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
  <section
    class="agent-shell"
    :class="{ 'agent-shell-compact': props.compact, 'drag-over': dragOver }"
    @dragenter="onDragEnter"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <header class="agent-toolbar">
      <div class="agent-toolbar-left">
        <button
          type="button"
          class="agent-model-pill"
          :class="{ ready: configured }"
          :title="configured ? agent.config?.model : '未配置模型 · 点击设置'"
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
        <span
          v-if="agent.syncing || auth.syncing"
          class="agent-sync-hint"
          role="status"
          aria-live="polite"
        >
          同步中…
        </span>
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

    <div class="agent-messages-wrap">
      <div
        ref="listRef"
        class="agent-messages"
        role="log"
        aria-live="polite"
        @scroll="updateScrollState"
      >
        <div v-if="agent.loading && !agent.messages.length" class="hint agent-center-hint">
          正在加载会话记录…
        </div>

        <div v-else-if="!agent.messages.length" class="agent-empty">
          <div class="agent-empty-mark" aria-hidden="true">✦</div>
          <h2>账与本 · AI 财务助手</h2>
          <p class="hint">
            支持极简口语记账、上传支付/账单截图识图记账、精确整数分收支分析与一键对账补差。单会话超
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

        <div v-if="agent.hasMore && agent.messages.length" class="agent-load-more">
          <button
            type="button"
            class="secondary agent-load-more-btn"
            :disabled="agent.loadingMore"
            @click="onLoadOlder"
          >
            {{ agent.loadingMore ? '正在加载更早消息…' : '加载更早消息' }}
          </button>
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
                    已执行 {{ msg.tool_steps.length }} 步工具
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

              <template v-if="msg.role === 'user'">
                <div
                  v-if="msg.images?.length"
                  class="agent-msg-images"
                  :class="{ single: msg.images.length === 1 }"
                >
                  <button
                    v-for="(img, imgIdx) in msg.images"
                    :key="imgIdx"
                    type="button"
                    class="agent-msg-image-btn"
                    :aria-label="`查看图片 ${img.name || imgIdx + 1}`"
                    @click="openImagePreview(img)"
                  >
                    <img
                      :src="imageDataUrl(img)"
                      :alt="img.name || '账单图片'"
                      loading="lazy"
                      decoding="async"
                    />
                  </button>
                </div>
                <p v-if="msg.content" class="agent-user-text">{{ msg.content }}</p>
              </template>
              <template v-else>
                <MarkdownBlocks v-if="msg.content" :content="msg.content" />
                <p v-else-if="msg.streaming" class="hint">{{ agent.statusText || '思考中…' }}</p>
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
                      <span>{{
                        card.occurred_time ? `${card.date} ${card.occurred_time}` : card.date
                      }}</span>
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

              <div
                v-if="msg.role === 'assistant' && msg.error"
                class="agent-msg-error"
                role="alert"
              >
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
      <button
        v-if="showScrollBottom"
        type="button"
        class="secondary agent-scroll-bottom-btn"
        aria-label="回到底部"
        title="回到底部"
        @click="jumpToBottom"
      >
        <svg
          viewBox="0 0 24 24"
          width="17"
          height="17"
          fill="none"
          stroke="currentColor"
          stroke-width="2.2"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M12 5v14" />
          <path d="m19 12-7 7-7-7" />
        </svg>
      </button>
    </div>

    <form class="agent-composer" @submit.prevent="submit">
      <div class="agent-composer-meta">
        <div class="agent-composer-meta-left">
          <span v-if="activeBookName" class="hint">当前账本：{{ activeBookName }}</span>
          <span v-else class="hint">未选账本（可跨账本查询或让助手新建账本）</span>
          <span v-if="agent.statusText" class="agent-live-status">{{ agent.statusText }}</span>
        </div>
        <div ref="effortMenuRef" class="agent-effort-picker">
          <button
            type="button"
            class="agent-effort-btn"
            :class="{
              active: Boolean(effectiveEffort && effectiveEffort !== 'none'),
              custom: Boolean(effortOverride),
            }"
            :disabled="!agent.config || agent.streaming || effortSaving"
            :aria-expanded="effortMenuOpen"
            aria-haspopup="menu"
            :title="effortButtonTitle"
            @click="toggleEffortMenu"
          >
            <svg
              viewBox="0 0 24 24"
              width="13"
              height="13"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path
                d="M12 3a6 6 0 0 0-4 10.5c.6.6 1 1.4 1 2.2V17h6v-1.3c0-.8.4-1.6 1-2.2A6 6 0 0 0 12 3Z"
              />
              <path d="M9.5 20h5" />
            </svg>
            <span>{{ effortSaving ? '保存中…' : effortButtonLabel }}</span>
            <svg
              class="agent-effort-caret"
              :class="{ open: effortMenuOpen }"
              viewBox="0 0 24 24"
              width="12"
              height="12"
              fill="none"
              stroke="currentColor"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path d="m6 9 6 6 6-6" />
            </svg>
          </button>
          <div
            v-if="effortMenuOpen"
            class="agent-effort-menu"
            role="menu"
            aria-label="选择模型思考强度"
          >
            <button
              v-for="opt in effortOptions"
              :key="opt.value || 'default'"
              type="button"
              role="menuitemradio"
              class="agent-effort-option"
              :class="{ selected: effortOverride === opt.value }"
              :aria-checked="effortOverride === opt.value"
              @click="selectEffort(opt.value)"
            >
              <span class="agent-effort-opt-head">
                <span class="agent-effort-opt-main">
                  <strong>{{ opt.label }}</strong>
                  <span v-if="opt.badge" class="agent-effort-opt-badge">{{ opt.badge }}</span>
                </span>
                <span
                  v-if="effortOverride === opt.value"
                  class="agent-effort-check"
                  aria-hidden="true"
                  >✓</span
                >
              </span>
              <span class="agent-effort-opt-desc">{{ opt.desc }}</span>
            </button>
          </div>
        </div>
      </div>
      <p v-if="imageError" class="agent-upload-error" role="alert">{{ imageError }}</p>
      <div v-if="pendingImages.length" class="agent-upload-strip" aria-label="待发送图片预览">
        <div v-for="(img, idx) in pendingImages" :key="idx" class="agent-upload-thumb">
          <button
            type="button"
            class="agent-upload-thumb-btn"
            :aria-label="`预览待发送图片 ${img.name || idx + 1}`"
            @click="openImagePreview(img)"
          >
            <img :src="imageDataUrl(img)" :alt="img.name || '待上传图片'" />
          </button>
          <button
            type="button"
            class="agent-upload-remove"
            :aria-label="`移除图片 ${idx + 1}`"
            @click="removePendingImage(idx)"
          >
            ✕
          </button>
        </div>
        <span class="agent-upload-hint"
          >已选 {{ pendingImages.length }}/{{ MAX_AGENT_IMAGES }} 张</span
        >
      </div>
      <div class="agent-composer-row">
        <input
          ref="fileInputRef"
          type="file"
          accept="image/jpeg,image/png,image/webp,image/gif"
          multiple
          class="sr-only"
          aria-label="选择要上传的图片"
          @change="onFileChange"
        />
        <button
          type="button"
          class="secondary agent-upload-btn"
          :disabled="agent.streaming || imageBusy || pendingImages.length >= MAX_AGENT_IMAGES"
          :title="`上传账单/支付截图（支持粘贴或拖拽，最多 ${MAX_AGENT_IMAGES} 张）`"
          aria-label="上传图片"
          @click="triggerFilePicker"
        >
          <svg
            viewBox="0 0 24 24"
            width="19"
            height="19"
            fill="none"
            stroke="currentColor"
            stroke-width="1.85"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <rect x="3" y="4" width="18" height="16" rx="2.5" />
            <circle cx="9" cy="10" r="1.6" />
            <path d="m21 16-4.8-4.8a1.5 1.5 0 0 0-2.1 0L6 19.3" />
          </svg>
        </button>
        <div class="agent-input-wrap" :data-replicated-value="draft">
          <textarea
            ref="inputRef"
            v-model="draft"
            name="agent_prompt"
            rows="1"
            aria-label="输入消息"
            :disabled="agent.streaming"
            @keydown="onKeydown"
            @paste="onPaste"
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
        <button v-else type="submit" class="agent-send-btn" :disabled="!canSend">发送</button>
      </div>
    </form>

    <dialog
      ref="previewDialogRef"
      class="agent-lightbox"
      aria-label="图片预览"
      @click="onPreviewBackdropClick"
      @close="previewSrc = ''"
    >
      <div class="agent-lightbox-body">
        <button
          type="button"
          class="agent-lightbox-close"
          aria-label="关闭图片预览"
          @click="closeImagePreview"
        >
          ✕
        </button>
        <img v-if="previewSrc" :src="previewSrc" :alt="previewAlt" />
      </div>
    </dialog>
  </section>
</template>
