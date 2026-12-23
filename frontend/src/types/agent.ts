export type ApiFormat = 'auto' | 'openai' | 'anthropic'
export type WriteMode = 'smart' | 'confirm_all' | 'auto_all'
export type ReasoningEffort = '' | 'none' | 'low' | 'medium' | 'high'
export type MemoryCategory = 'habit' | 'mapping' | 'budget' | 'note'
export type AgentImageMime = 'image/jpeg' | 'image/png' | 'image/webp' | 'image/gif'

export interface AgentImage {
  media_type: AgentImageMime
  data?: string
  url?: string
  name?: string
}

export interface AgentConfig {
  configured: boolean
  env_ready: boolean
  config_error: string
  base_url: string
  api_format: ApiFormat
  model: string
  default_model: string
  reasoning_effort?: ReasoningEffort
  reasoning_effort_override?: ReasoningEffort
  default_reasoning_effort?: ReasoningEffort
  has_key: boolean
  key_hint: string
  use_proxy: boolean
  write_mode: WriteMode
  context_limit: number
  allow_local_llm: boolean
  proxy_default: string | null
  web_search_enabled?: boolean
  web_search_provider?: string
  web_search_has_key?: boolean
  web_search_key_hint?: string
  web_search_error?: string
  updated_at: string | null
}

export interface AgentToolStep {
  call_id?: string
  name: string
  label: string
  ok?: boolean
  running?: boolean
}

export interface TransactionRecordedCard {
  type: 'transaction_recorded'
  ledger_id: string
  ledger_name: string
  currency: string
  transaction_id: string
  kind: string
  kind_label: string
  date: string
  occurred_time?: string | null
  amount: string
  category_name: string
  account_text: string
  memo: string
  status: 'active' | 'void'
}

export interface PendingActionCard {
  type: 'pending_action'
  action_id: string
  action_type: string
  status: 'pending' | 'executed' | 'cancelled' | 'expired'
  title: string
  subtitle?: string
  details?: string[]
  created_at?: string
  resolved_at?: string | null
}

export type AgentCard = TransactionRecordedCard | PendingActionCard

export interface AgentMessage {
  id: number | string
  role: 'user' | 'assistant' | 'system_notice'
  content: string
  images?: AgentImage[]
  tool_steps: AgentToolStep[]
  cards: AgentCard[]
  compacted?: boolean
  created_at: string
  streaming?: boolean
  error?: string
}

export interface AgentCardStatuses {
  pending_actions: Record<
    string,
    { status: PendingActionCard['status']; resolved_at?: string | null }
  >
  voided_tx_ids: string[]
}

export interface AgentSessionView {
  mode?: 'full' | 'delta'
  summary?: string
  compaction_count: number
  context_tokens: number
  context_limit: number
  updated_at: string | null
  messages: AgentMessage[]
  has_more?: boolean
  next_before_id?: number | null
  card_statuses?: AgentCardStatuses
}

export interface AgentMemory {
  id: string
  category: MemoryCategory
  content: string
  created_at?: string
  updated_at?: string
}

export interface AgentSkill {
  id: string
  name: string
  title: string
  description: string
  instructions: string
  builtin: boolean
  enabled: boolean
  updated_at?: string
}
