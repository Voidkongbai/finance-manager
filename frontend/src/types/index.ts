export type Money = string
export type Kind = 'income' | 'expense' | 'transfer' | 'repayment' | 'refund'
export type AccountType = 'cash' | 'bank' | 'credit' | 'other'
export interface User {
  id: string
  username: string
  expires_at: number
}
export interface Session {
  user: User
  csrf_token: string
}
export interface BootstrapPayload {
  user: User
  csrf_token: string
  ledgers: Ledger[]
  active_ledger_id: string
  accounts: Account[]
  categories: Category[]
  global_balances: GlobalBalances | null
  stats: Statistics | null
  agent_config: import('./agent').AgentConfig | null
  agent_session: import('./agent').AgentSessionView | null
}
export interface Ledger {
  id: string
  name: string
  currency: string
  owner_user_id: string
}
export interface AccountIdentity {
  id: string
  name: string
  type: AccountType
  origin_ledger_name: string
  origin_external_key: string
}
export interface Account extends AccountIdentity {
  shared_account_id: string
  alias_ids: string[]
  external_key: string
  opening_balance: Money
}
export interface Category {
  id: string
  external_key: string
  name: string
  kind: 'income' | 'expense'
  icon: string
}
export interface Transaction {
  id: string
  external_key: string
  kind: Kind
  date: string
  occurred_time?: string | null
  amount: Money
  source_account_id: string | null
  destination_account_id: string | null
  source_account_archived_name?: string
  destination_account_archived_name?: string
  category_id: string | null
  refund_of_id: string | null
  refund_original_kind?: 'income' | 'expense'
  memo: string
  status: 'active' | 'void'
  void_reason: string
}
export interface TransactionDetail extends Transaction {
  revision: string
  refunded_amount?: Money
  refundable_amount?: Money
}
export interface TransactionInput {
  kind: Kind
  date: string
  occurred_time?: string | null
  amount: Money
  source_account_id?: string
  destination_account_id?: string
  category_id?: string
  refund_of_id?: string
  memo: string
}
export interface Page<T> {
  total: number
  limit: number
  offset: number
  items: T[]
}
export interface AssetGroup {
  currency: string
  net_balance: Money
  assets: Money
  liabilities: Money
  items: (AccountIdentity & { opening_balance: Money; balance: Money })[]
}
export interface GlobalBalances {
  as_of: string | null
  groups: AssetGroup[]
}
export interface Totals {
  income: Money
  gross_expense: Money
  refunds: Money
  net_expense: Money
  net_income: Money
}
export interface Statistics {
  currency: string
  start_date: string | null
  end_date: string | null
  total: Totals
  months: (Totals & { month: string })[]
  categories: (Totals & {
    category_id: string
    name: string
    kind: 'income' | 'expense'
    icon: string
  })[]
}
export interface CombinedStatistics {
  ledger_count: number
  groups: (Statistics & { ledger_count: number })[]
}
export interface ImportResult {
  dry_run: boolean
  committed: boolean
  counts: Record<'accounts' | 'categories' | 'transactions', { inserted: number; skipped: number }>
}
export const kindNames: Record<Kind, string> = {
  income: '收入',
  expense: '支出',
  transfer: '转账',
  repayment: '还款',
  refund: '退款',
}
export const accountNames: Record<AccountType, string> = {
  cash: '现金',
  bank: '银行卡',
  credit: '信用卡',
  other: '其他',
}

export interface RecurringBillSettings {
  name: string
  amount: Money
  account_id: string
  category_id: string
}
export type RecurringIntervalUnit = 'day' | 'week' | 'month' | 'year'
export interface RecurringBill extends RecurringBillSettings {
  id: string
  first_due_date: string
  interval_unit: RecurringIntervalUnit
  interval_count: number
  frequency_locked: boolean
  active: boolean
  status: 'paid' | 'pending' | 'paused' | 'void' | 'not_started' | 'not_due'
  due_date: string | null
  paid_date: string | null
  paid_amount: Money | null
}
