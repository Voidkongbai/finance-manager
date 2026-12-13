import { reactive } from 'vue'
import { readable, request, streamSsePost } from '../api/client'
import { onIdentityReset } from './auth'
import { ledger, loadBooks, refresh } from './ledger'
import type {
  AgentCard,
  AgentConfig,
  AgentMemory,
  AgentMessage,
  AgentSessionView,
  AgentSkill,
  ApiFormat,
  MemoryCategory,
  WriteMode,
} from '../types/agent'

export const agent = reactive({
  loaded: false,
  loading: false,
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

export function resetAgentState() {
  streamController?.abort()
  streamController = null
  agent.loaded = false
  agent.loading = false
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
  if (agent.loading) return
  if (agent.loaded && !force) return
  agent.loading = true
  agent.error = ''
  try {
    const qs = ledger.id ? `?active_ledger_id=${encodeURIComponent(ledger.id)}` : ''
    const [cfg, session] = await Promise.all([
      request<AgentConfig>('/api/agent/config'),
      request<AgentSessionView>(`/api/agent/session${qs}`),
    ])
    agent.config = cfg
    applySession(session)
    agent.loaded = true
  } catch (e) {
    agent.error = readable(e)
  } finally {
    agent.loading = false
  }
}

function applySession(session: AgentSessionView) {
  agent.summary = session.summary
  agent.compactionCount = session.compaction_count
  agent.contextTokens = session.context_tokens
  agent.contextLimit = session.context_limit || 200000
  agent.messages = session.messages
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

export async function saveConfig(payload: {
  base_url: string
  api_format: ApiFormat
  model: string
  api_key?: string
  clear_key?: boolean
  use_proxy: boolean
  write_mode: WriteMode
  context_limit: number
}) {
  const body: Record<string, unknown> = {
    base_url: payload.base_url.trim(),
    api_format: payload.api_format,
    model: payload.model.trim(),
    use_proxy: payload.use_proxy,
    write_mode: payload.write_mode,
    context_limit: Math.round(payload.context_limit),
    clear_key: Boolean(payload.clear_key),
  }
  if (payload.api_key && payload.api_key.trim()) {
    body.api_key = payload.api_key.trim()
  }
  const updated = await request<AgentConfig>('/api/agent/config', {
    method: 'PUT',
    json: body,
  })
  agent.config = updated
  agent.contextLimit = updated.context_limit || 200000
  return updated
}

export async function clearStoredKey() {
  const updated = await request<AgentConfig>('/api/agent/config/key', { method: 'DELETE' })
  agent.config = updated
  return updated
}

export async function fetchProviderModels(payload: {
  base_url?: string
  api_format?: ApiFormat
  api_key?: string
  use_proxy?: boolean
}) {
  const body: Record<string, unknown> = {}
  if (payload.base_url?.trim()) body.base_url = payload.base_url.trim()
  if (payload.api_format) body.api_format = payload.api_format
  if (payload.api_key?.trim()) body.api_key = payload.api_key.trim()
  if (payload.use_proxy !== undefined) body.use_proxy = payload.use_proxy
  return request<{ models: string[]; detected_format: string }>('/api/agent/config/models', {
    method: 'POST',
    json: body,
    timeoutMs: 30000,
  })
}

export async function testProviderConnection(payload: {
  base_url?: string
  api_format?: ApiFormat
  model?: string
  api_key?: string
  use_proxy?: boolean
}) {
  const body: Record<string, unknown> = {}
  if (payload.base_url?.trim()) body.base_url = payload.base_url.trim()
  if (payload.api_format) body.api_format = payload.api_format
  if (payload.model?.trim()) body.model = payload.model.trim()
  if (payload.api_key?.trim()) body.api_key = payload.api_key.trim()
  if (payload.use_proxy !== undefined) body.use_proxy = payload.use_proxy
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
  streamController?.abort()
  streamController = null
  agent.streaming = false
  agent.statusText = ''
}

export async function sendMessage(rawText: string) {
  const text = rawText.trim()
  if (!text || agent.streaming) return
  agent.error = ''
  agent.notice = ''
  agent.streaming = true
  agent.statusText = '思考中…'

  const userMsg: AgentMessage = {
    id: `local-u-${Date.now()}`,
    role: 'user',
    content: text,
    tool_steps: [],
    cards: [],
    created_at: new Date().toISOString(),
  }
  const assistantMsg: AgentMessage = {
    id: `local-a-${Date.now()}`,
    role: 'assistant',
    content: '',
    tool_steps: [],
    cards: [],
    created_at: new Date().toISOString(),
    streaming: true,
  }
  agent.messages.push(userMsg, assistantMsg)

  streamController = new AbortController()
  let mutated = false

  try {
    await streamSsePost(
      '/api/agent/chat',
      { message: text, active_ledger_id: ledger.id || null },
      (evt) => {
        const type = String(evt.type || '')
        if (type === 'user_saved' && evt.id) {
          userMsg.id = evt.id as number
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
          if (cards.length) assistantMsg.cards.push(...cards)
          if (evt.mutated) mutated = true
        } else if (type === 'done') {
          assistantMsg.streaming = false
          const msg = evt.message as AgentMessage | undefined
          if (msg) {
            assistantMsg.id = msg.id
            assistantMsg.content = msg.content
            assistantMsg.tool_steps = msg.tool_steps || assistantMsg.tool_steps
            assistantMsg.cards = msg.cards || assistantMsg.cards
            assistantMsg.created_at = msg.created_at
          }
          if (typeof evt.context_tokens === 'number') agent.contextTokens = evt.context_tokens
          if (typeof evt.context_limit === 'number') agent.contextLimit = evt.context_limit
          if (evt.mutated) mutated = true
        } else if (type === 'error') {
          agent.error = String(evt.message || '助手处理失败')
        }
      },
      streamController.signal,
    )
    if (mutated) await syncLedgerAfterMutation()
  } catch (e) {
    const msg = readable(e)
    if (msg) {
      agent.error = msg
      if (!assistantMsg.content && !assistantMsg.tool_steps.length) {
        agent.messages = agent.messages.filter((m) => m !== assistantMsg)
      }
    }
  } finally {
    assistantMsg.streaming = false
    agent.streaming = false
    agent.statusText = ''
    streamController = null
  }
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
