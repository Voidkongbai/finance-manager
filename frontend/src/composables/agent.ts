import { reactive } from 'vue'
import { readable, request, streamSsePost } from '../api/client'
import {
  auth,
  onBootstrapApplied,
  onCacheHydrate,
  onIdentityReset,
  waitForServerSession,
} from './auth'
import { ledger, loadBooks, refresh } from './ledger'
import { type AgentSnapshot, readAgentSnapshot, saveAgentSnapshot } from '../utils/local-cache'
import type {
  AgentCard,
  AgentConfig,
  AgentImage,
  AgentMemory,
  AgentMessage,
  AgentSessionView,
  AgentSkill,
  ApiFormat,
  MemoryCategory,
  ReasoningEffort,
  WriteMode,
} from '../types/agent'

export const REASONING_EFFORT_LABELS: Record<Exclude<ReasoningEffort, ''>, string> = {
  none: '关闭',
  low: '低',
  medium: '中',
  high: '高',
}

export function formatReasoningEffort(effort?: ReasoningEffort | string | null): string {
  if (!effort) return '默认'
  return REASONING_EFFORT_LABELS[effort as Exclude<ReasoningEffort, ''>] || '默认'
}

export const agent = reactive({
  loaded: false,
  loading: false,
  syncing: false,
  loadingMore: false,
  hasMore: false,
  nextBeforeId: null as number | null,
  streaming: false,
  statusText: '',
  error: '',
  notice: '',
  drawerOpen: false,
  settingsOpen: false,
  settingsTab: 'provider' as 'provider' | 'context' | 'memories' | 'skills',
  actionBusyId: '',
  undoBusyId: '',
  dataVersion: 0,
  config: null as AgentConfig | null,
  summary: '',
  compactionCount: 0,
  contextTokens: 0,
  contextLimit: 200000,
  messages: [] as AgentMessage[],
  memories: [] as AgentMemory[],
  skills: [] as AgentSkill[],
})

let streamController: AbortController | null = null
let abortedByUser = false
let hydratedFromCache = false

function persistAgent(userId?: string) {
  const uid = userId || auth.user?.id
  if (!uid) return
  void saveAgentSnapshot(uid, {
    config: agent.config,
    summary: agent.summary,
    compactionCount: agent.compactionCount,
    contextTokens: agent.contextTokens,
    contextLimit: agent.contextLimit,
    messages: agent.messages,
    hasMore: agent.hasMore,
    nextBeforeId: agent.nextBeforeId,
  })
}

function lastServerMessageId(): number | null {
  for (let i = agent.messages.length - 1; i >= 0; i--) {
    const id = agent.messages[i].id
    if (typeof id === 'number' && Number.isInteger(id) && id > 0) return id
  }
  return null
}

function applyAgentSnapshot(snap: AgentSnapshot) {
  if (snap.config) agent.config = snap.config
  agent.summary = snap.summary
  agent.compactionCount = snap.compactionCount
  agent.contextTokens = snap.contextTokens
  agent.contextLimit = snap.contextLimit || 200000
  agent.messages = snap.messages
  agent.hasMore = Boolean(snap.hasMore)
  agent.nextBeforeId = snap.nextBeforeId ?? null
  agent.loaded = true
  hydratedFromCache = true
}

export function resetAgentState() {
  streamController?.abort()
  streamController = null
  hydratedFromCache = false
  agent.loaded = false
  agent.loading = false
  agent.syncing = false
  agent.loadingMore = false
  agent.hasMore = false
  agent.nextBeforeId = null
  agent.streaming = false
  agent.statusText = ''
  agent.error = ''
  agent.notice = ''
  agent.drawerOpen = false
  agent.settingsOpen = false
  agent.actionBusyId = ''
  agent.undoBusyId = ''
  agent.config = null
  agent.summary = ''
  agent.compactionCount = 0
  agent.contextTokens = 0
  agent.messages = []
  agent.memories = []
  agent.skills = []
}

onIdentityReset(resetAgentState)

onCacheHydrate(({ agent: snap }) => {
  if (!snap) return
  applyAgentSnapshot(snap)
})

onBootstrapApplied((payload) => {
  if (!payload.agent_config && !payload.agent_session) return
  if (payload.agent_config) {
    agent.config = payload.agent_config
  }
  if (payload.agent_session) {
    applySessionResponse(payload.agent_session)
  }
  agent.loaded = true
  agent.loading = false
  agent.syncing = false
  hydratedFromCache = false
  persistAgent(payload.user.id)
})

export function formatTokenCount(tokens: number): string {
  if (tokens >= 1000) return `${(tokens / 1000).toFixed(1)}k`
  return `${tokens}`
}

async function syncLedgerAfterMutation() {
  agent.dataVersion++
  try {
    const books = await request<typeof ledger.books>('/api/ledgers')
    const changedBooks = books.length !== ledger.books.length
    ledger.books = books
    if (changedBooks && !ledger.id && books.length) {
      await loadBooks()
      return
    }
    if (ledger.id) await refresh()
  } catch {
    // 后台刷新失败不阻断对话流程
  }
}

export async function loadAgent(force = false) {
  if (agent.loading || agent.syncing) return
  if (!force && auth.syncing && auth.bootstrapIncludesAgent) {
    await waitForServerSession()
    if (agent.loaded && !hydratedFromCache) return
  }
  if (agent.loaded && !hydratedFromCache && !force) return

  // 首次进入 AI 助手且已登录时，优先尝试从本地 IndexedDB 0ms 秒开展示
  const uid = auth.user?.id
  if (!force && !agent.loaded && uid) {
    const snap = await readAgentSnapshot(uid)
    if (snap && !agent.loaded) {
      applyAgentSnapshot(snap)
    }
  }

  const useDelta = !force && hydratedFromCache && agent.messages.length > 0
  const sinceId = useDelta ? lastServerMessageId() : null
  const background = agent.loaded && agent.messages.length > 0 && !force

  if (background) agent.syncing = true
  else agent.loading = true
  agent.error = ''
  try {
    const params = new URLSearchParams()
    if (ledger.id) params.set('active_ledger_id', ledger.id)
    if (sinceId !== null) {
      params.set('since_id', String(sinceId))
      params.set('known_compaction_count', String(agent.compactionCount))
    }
    const qs = params.toString() ? `?${params.toString()}` : ''
    const [cfg, session] = await Promise.all([
      request<AgentConfig>('/api/agent/config'),
      request<AgentSessionView>(`/api/agent/session${qs}`),
    ])
    agent.config = cfg
    applySessionResponse(session)
    agent.loaded = true
    hydratedFromCache = false
    persistAgent(uid)
  } catch (e) {
    if (!background) agent.error = readable(e)
  } finally {
    agent.loading = false
    agent.syncing = false
  }
}

function applySession(session: AgentSessionView) {
  agent.summary = session.summary ?? ''
  agent.compactionCount = session.compaction_count
  agent.contextTokens = session.context_tokens
  agent.contextLimit = session.context_limit || 200000
  agent.messages = session.messages
  agent.hasMore = Boolean(session.has_more)
  agent.nextBeforeId = session.next_before_id ?? null
}

function applySessionResponse(session: AgentSessionView) {
  if (session.mode !== 'delta') {
    applySession(session)
    return
  }
  if (typeof session.summary === 'string') agent.summary = session.summary
  agent.compactionCount = session.compaction_count
  if (session.context_tokens > 0) agent.contextTokens = session.context_tokens
  agent.contextLimit = session.context_limit || 200000

  if (session.messages.length) {
    const existingIds = new Set(agent.messages.map((m) => String(m.id)))
    for (const msg of session.messages) {
      if (!existingIds.has(String(msg.id))) {
        agent.messages.push(msg)
        existingIds.add(String(msg.id))
      }
    }
  }

  const statuses = session.card_statuses
  if (statuses) {
    const voidedSet = new Set(statuses.voided_tx_ids || [])
    const pendingMap = statuses.pending_actions || {}
    for (const msg of agent.messages) {
      for (const card of msg.cards) {
        if (card.type === 'pending_action' && pendingMap[card.action_id]) {
          card.status = pendingMap[card.action_id].status
          card.resolved_at = pendingMap[card.action_id].resolved_at ?? card.resolved_at
        } else if (card.type === 'transaction_recorded' && voidedSet.has(card.transaction_id)) {
          card.status = 'void'
        }
      }
    }
  }
}

export async function loadOlderMessages(): Promise<boolean> {
  if (agent.loadingMore || !agent.hasMore || !agent.nextBeforeId) return false
  agent.loadingMore = true
  agent.error = ''
  try {
    const params = new URLSearchParams({
      before_id: String(agent.nextBeforeId),
      limit: '30',
    })
    if (ledger.id) params.set('active_ledger_id', ledger.id)
    const older = await request<AgentSessionView>(`/api/agent/session?${params.toString()}`)
    const existingIds = new Set(agent.messages.map((m) => String(m.id)))
    const fresh = older.messages.filter((m) => !existingIds.has(String(m.id)))
    if (fresh.length) {
      agent.messages = [...fresh, ...agent.messages]
    }
    agent.hasMore = Boolean(older.has_more)
    agent.nextBeforeId = older.next_before_id ?? null
    return fresh.length > 0
  } catch (e) {
    agent.error = readable(e)
    return false
  } finally {
    agent.loadingMore = false
  }
}

export async function loadMemories() {
  const res = await request<{ items: AgentMemory[] }>('/api/agent/memories')
  agent.memories = res.items
}

export async function loadSkills() {
  const res = await request<{ items: AgentSkill[] }>('/api/agent/skills')
  agent.skills = res.items
}

export function openAgentSettings(
  tab: 'provider' | 'context' | 'memories' | 'skills' = 'provider',
) {
  agent.settingsTab = tab
  agent.settingsOpen = true
  void loadAgent()
  if (tab === 'memories') void loadMemories().catch(() => {})
  if (tab === 'skills') void loadSkills().catch(() => {})
}

export async function loadConfig() {
  const cfg = await request<AgentConfig>('/api/agent/config')
  agent.config = cfg
  agent.contextLimit = cfg.context_limit || 200000
  return cfg
}

export async function saveConfig(payload: {
  model: string
  write_mode: WriteMode
  context_limit: number
  reasoning_effort?: ReasoningEffort
}) {
  const body: Record<string, unknown> = {
    model: payload.model.trim(),
    write_mode: payload.write_mode,
    context_limit: Math.round(payload.context_limit),
  }
  if (payload.reasoning_effort !== undefined) {
    body.reasoning_effort = payload.reasoning_effort
  }
  const updated = await request<AgentConfig>('/api/agent/config', {
    method: 'PUT',
    json: body,
  })
  agent.config = updated
  agent.contextLimit = updated.context_limit || 200000
  persistAgent()
  return updated
}

export async function setReasoningEffort(effort: ReasoningEffort) {
  const cfg = agent.config
  if (!cfg) return null
  return saveConfig({
    model: cfg.model === cfg.default_model ? '' : cfg.model,
    write_mode: cfg.write_mode,
    context_limit: cfg.context_limit || 200000,
    reasoning_effort: effort,
  })
}

export async function fetchProviderModels() {
  return request<{ models: string[]; detected_format: string }>('/api/agent/config/models', {
    method: 'POST',
    json: {},
    timeoutMs: 30000,
  })
}

export async function testProviderConnection(payload?: { model?: string }) {
  const body: Record<string, unknown> = {}
  if (payload?.model?.trim()) body.model = payload.model.trim()
  return request<{ ok: boolean; model: string; detected_format: string; reply: string }>(
    '/api/agent/config/test',
    {
      method: 'POST',
      json: body,
      timeoutMs: 45000,
    },
  )
}

export function stopStream() {
  abortedByUser = true
  streamController?.abort()
  streamController = null
  agent.streaming = false
  agent.statusText = ''
}

function cardIdentity(card: AgentCard): string {
  if (card.type === 'transaction_recorded') return `tx:${card.transaction_id}`
  return `act:${card.action_id}`
}

function mergeCards(existing: AgentCard[], incoming: AgentCard[]): AgentCard[] {
  const out = [...existing]
  const indexByKey = new Map(out.map((c, idx) => [cardIdentity(c), idx]))
  for (const card of incoming) {
    const key = cardIdentity(card)
    const idx = indexByKey.get(key)
    if (idx !== undefined) out[idx] = card
    else {
      indexByKey.set(key, out.length)
      out.push(card)
    }
  }
  return out
}

async function runChatTurn(
  userMsg: AgentMessage,
  retryLast: boolean,
  existingAssistant?: AgentMessage,
) {
  agent.error = ''
  agent.notice = ''
  agent.streaming = true
  agent.statusText = '思考中…'
  abortedByUser = false

  let assistantMsg: AgentMessage
  if (existingAssistant) {
    assistantMsg = existingAssistant
    assistantMsg.error = ''
    assistantMsg.streaming = true
  } else {
    assistantMsg = {
      id: `local-a-${Date.now()}`,
      role: 'assistant',
      content: '',
      tool_steps: [],
      cards: [],
      created_at: new Date().toISOString(),
      streaming: true,
    }
    agent.messages.push(assistantMsg)
  }

  streamController = new AbortController()
  let mutated = false
  let gotDone = false
  let streamError = ''

  try {
    await streamSsePost(
      '/api/agent/chat',
      {
        message: userMsg.content,
        images: retryLast ? [] : (userMsg.images || []).filter((img) => Boolean(img.data)),
        active_ledger_id: ledger.id || null,
        retry_last: retryLast,
      },
      (evt) => {
        const type = String(evt.type || '')
        if (type === 'user_saved' && evt.id) {
          userMsg.id = evt.id as number
          if (evt.created_at) userMsg.created_at = String(evt.created_at)
          if (userMsg.images?.length) {
            userMsg.images = userMsg.images.map((img, idx) => ({
              ...img,
              url: `/api/agent/messages/${evt.id}/images/${idx}`,
            }))
          }
        } else if (type === 'status') {
          agent.statusText = String(evt.text || '')
        } else if (type === 'compacted') {
          agent.compactionCount = Number(evt.compaction_count || agent.compactionCount)
          agent.contextTokens = Number(evt.context_tokens || agent.contextTokens)
          agent.notice = String(evt.message || '上下文已自动压缩')
        } else if (type === 'text_delta') {
          agent.statusText = ''
          assistantMsg.content += String(evt.text || '')
        } else if (type === 'tool_start') {
          const label = String(evt.label || evt.name || '调用工具')
          agent.statusText = `${label}…`
          assistantMsg.tool_steps.push({
            call_id: String(evt.call_id || ''),
            name: String(evt.name || ''),
            label,
            running: true,
          })
        } else if (type === 'tool_end') {
          agent.statusText = '整理回复中…'
          const cid = String(evt.call_id || '')
          const step = assistantMsg.tool_steps.find((s) => s.call_id === cid && s.running)
          if (step) {
            step.running = false
            step.ok = Boolean(evt.ok)
          }
          const cards = (evt.cards as AgentCard[] | undefined) || []
          if (cards.length) assistantMsg.cards = mergeCards(assistantMsg.cards, cards)
          if (evt.mutated) mutated = true
        } else if (type === 'done') {
          gotDone = true
          assistantMsg.streaming = false
          assistantMsg.error = ''
          const msg = evt.message as AgentMessage | undefined
          if (msg) {
            assistantMsg.id = msg.id
            assistantMsg.content = msg.content
            if (msg.tool_steps?.length) assistantMsg.tool_steps = msg.tool_steps
            if (msg.cards?.length) {
              assistantMsg.cards = mergeCards(assistantMsg.cards, msg.cards)
            }
            assistantMsg.created_at = msg.created_at
          }
          if (typeof evt.context_tokens === 'number') agent.contextTokens = evt.context_tokens
          if (typeof evt.context_limit === 'number') agent.contextLimit = evt.context_limit
          if (evt.mutated) mutated = true
        } else if (type === 'error') {
          streamError = String(evt.message || '助手处理失败')
        }
      },
      streamController.signal,
    )
    if (streamError) {
      assistantMsg.error = streamError
    } else if (!abortedByUser && !gotDone) {
      assistantMsg.error = '连接意外中断，上游模型未返回完整回复，请点击重新发送'
    } else if (!abortedByUser && !assistantMsg.content.trim()) {
      assistantMsg.error = '上游模型未返回任何内容，请点击重新发送或切换模型'
    }
  } catch (e) {
    if (abortedByUser) {
      if (!assistantMsg.content) {
        assistantMsg.error = '已停止本次生成，可点击重新发送'
      }
    } else {
      assistantMsg.error = readable(e) || '请求失败，请点击重新发送'
    }
  } finally {
    assistantMsg.streaming = false
    agent.streaming = false
    agent.statusText = ''
    streamController = null
    abortedByUser = false
    persistAgent()
    if (mutated) await syncLedgerAfterMutation()
  }
}

export async function sendMessage(rawText: string, images: AgentImage[] = []) {
  const text = rawText.trim()
  if ((!text && !images.length) || agent.streaming) return
  // 仅清理纯空错误气泡；若已产出卡片或已执行工具则保留卡片，仅消除红框
  while (agent.messages.length) {
    const tail = agent.messages[agent.messages.length - 1]
    if (tail.role !== 'assistant' || !tail.error) break
    if (tail.cards.length || tail.tool_steps.length) {
      tail.error = ''
      break
    }
    agent.messages.pop()
  }
  const userMsg: AgentMessage = {
    id: `local-u-${Date.now()}`,
    role: 'user',
    content: text,
    images: images.length ? [...images] : [],
    tool_steps: [],
    cards: [],
    created_at: new Date().toISOString(),
  }
  agent.messages.push(userMsg)
  await runChatTurn(userMsg, false)
}

export async function retryLastMessage() {
  if (agent.streaming) return
  let existingAssistant: AgentMessage | undefined
  if (agent.messages.length) {
    const tail = agent.messages[agent.messages.length - 1]
    if (tail.role === 'assistant' && tail.error) {
      if (tail.cards.length || tail.tool_steps.length) {
        // 保留已生成的卡片和工具步骤，原地续跑完成最终回复
        existingAssistant = tail
      } else {
        agent.messages.pop()
      }
    }
  }
  const lastUser = [...agent.messages].reverse().find((m) => m.role === 'user')
  if (!lastUser) return
  const canResumeOnServer = typeof lastUser.id === 'number'
  await runChatTurn(lastUser, canResumeOnServer, existingAssistant)
}

export async function confirmPendingAction(actionId: string) {
  if (agent.actionBusyId) return
  agent.actionBusyId = actionId
  agent.error = ''
  try {
    await request(`/api/agent/actions/${encodeURIComponent(actionId)}/confirm`, { method: 'POST' })
    for (const m of agent.messages) {
      for (const c of m.cards) {
        if (c.type === 'pending_action' && c.action_id === actionId) {
          c.status = 'executed'
        }
      }
    }
    agent.notice = '已确认并写入账本。'
    persistAgent()
    await syncLedgerAfterMutation()
  } catch (e) {
    agent.error = readable(e)
  } finally {
    agent.actionBusyId = ''
  }
}

export async function cancelPendingAction(actionId: string) {
  if (agent.actionBusyId) return
  agent.actionBusyId = actionId
  agent.error = ''
  try {
    await request(`/api/agent/actions/${encodeURIComponent(actionId)}/cancel`, { method: 'POST' })
    for (const m of agent.messages) {
      for (const c of m.cards) {
        if (c.type === 'pending_action' && c.action_id === actionId) {
          c.status = 'cancelled'
        }
      }
    }
    agent.notice = '已取消该待确认操作。'
    persistAgent()
  } catch (e) {
    agent.error = readable(e)
  } finally {
    agent.actionBusyId = ''
  }
}

export async function undoRecordedTransaction(ledgerId: string, transactionId: string) {
  if (agent.undoBusyId) return
  agent.undoBusyId = transactionId
  agent.error = ''
  try {
    await request(
      `/api/ledgers/${encodeURIComponent(ledgerId)}/transactions/${encodeURIComponent(transactionId)}/void`,
      { method: 'POST', json: { reason: 'AI 助手卡片一键撤销' } },
    )
    for (const m of agent.messages) {
      for (const c of m.cards) {
        if (c.type === 'transaction_recorded' && c.transaction_id === transactionId) {
          c.status = 'void'
        }
      }
    }
    agent.notice = '已撤销（作废）该笔流水。'
    persistAgent()
    await syncLedgerAfterMutation()
  } catch (e) {
    agent.error = readable(e)
  } finally {
    agent.undoBusyId = ''
  }
}

export async function compactConversation() {
  agent.error = ''
  agent.notice = ''
  agent.statusText = '正在压缩上下文…'
  try {
    const res = await request<{ compacted: boolean; reason?: string; compaction_count: number }>(
      '/api/agent/session/compact',
      { method: 'POST', timeoutMs: 60000 },
    )
    if (res.compacted) {
      agent.notice = `已完成第 ${res.compaction_count} 次上下文压缩。`
      await loadAgent(true)
    } else {
      agent.notice = res.reason || '当前对话较短，无需压缩。'
    }
  } catch (e) {
    agent.error = readable(e)
  } finally {
    agent.statusText = ''
  }
}

export async function resetConversation() {
  agent.error = ''
  agent.notice = ''
  await request('/api/agent/session/reset', { method: 'POST' })
  agent.summary = ''
  agent.compactionCount = 0
  agent.contextTokens = 0
  agent.messages = []
  agent.hasMore = false
  agent.nextBeforeId = null
  persistAgent()
  agent.notice = '已清空单会话历史（长期记忆与配置已保留）。'
}

export async function addMemory(category: MemoryCategory, content: string) {
  const item = await request<AgentMemory>('/api/agent/memories', {
    method: 'POST',
    json: { category, content: content.trim() },
  })
  agent.memories.unshift(item)
  return item
}

export async function deleteMemory(id: string) {
  await request(`/api/agent/memories/${encodeURIComponent(id)}`, { method: 'DELETE' })
  agent.memories = agent.memories.filter((m) => m.id !== id)
}

export async function saveCustomSkill(
  payload: { name: string; description: string; instructions: string; enabled: boolean },
  editId?: string,
) {
  if (editId) {
    const updated = await request<AgentSkill>(`/api/agent/skills/${encodeURIComponent(editId)}`, {
      method: 'PUT',
      json: payload,
    })
    agent.skills = agent.skills.map((s) => (s.id === editId ? updated : s))
    return updated
  }
  const created = await request<AgentSkill>('/api/agent/skills', {
    method: 'POST',
    json: payload,
  })
  agent.skills.push(created)
  return created
}

export async function deleteCustomSkill(id: string) {
  await request(`/api/agent/skills/${encodeURIComponent(id)}`, { method: 'DELETE' })
  agent.skills = agent.skills.filter((s) => s.id !== id)
}
