import { cents, money } from './finance'

export type AssetStatus = 'holding' | 'archived' | 'disposed'
export const assetStatuses: Record<AssetStatus, string> = {
  holding: '持有中',
  archived: '已归档',
  disposed: '已处置',
}
export interface AssetCategory {
  id: string
  name: string
  icon: string
}
export interface AssetFields {
  name: string
  category_id: string
  location: string
  emoji: string
  unit_price: string
  quantity: number
  purchase_date: string | null
  tags: string[]
  note: string
}
export interface Valuation {
  id: string
  date: string
  amount: string
  note: string
  created_at: string
}
export interface AssetItem extends AssetFields {
  id: string
  purchase_date: string
  status: AssetStatus
  status_date: string | null
  revision: number
  created_at: string
  updated_at: string
  cost: string
  holding_days: number
  daily_cost: string
  latest_valuation: Valuation | null
  depreciation: {
    amount: string
    percent: string | null
    daily_loss: string | null
    days: number
  } | null
}
export interface AssetDetail extends AssetItem {
  valuations: Valuation[]
  history: {
    id: number
    action: string
    created_at: string
    detail: { before?: AssetStatus; after?: AssetStatus }
  }[]
}
interface AssetTotals {
  records: number
  quantity: number
  cost: string
  appraised_value: string | null
  unappraised: number
}
export interface Inventory {
  as_of: string
  currency: 'CNY'
  categories: AssetCategory[]
  items: AssetItem[]
  summary: AssetTotals & {
    daily_sum: string
    daily_weighted: string
    by_category: (AssetTotals & { category_id: string })[]
  }
}
export interface ImportResult {
  added_items: number
  skipped_items: number
  added_categories: number
  skipped_images: number
}

export const amountText = (value: string) => '¥' + money(value)
export const assetSorts = {
  recent: '最近更新',
  updatedAsc: '最早更新',
  createdDesc: '最近添加',
  oldest: '最早添加',
  cost: '购入成本最高',
  costAsc: '购入成本最低',
  daily: '日均分摊最高',
  dailyAsc: '日均分摊最低',
  name: '名称',
}
export type AssetSort = keyof typeof assetSorts
const names = new Intl.Collator('zh-Hans-CN')
function compare(a: bigint, b: bigint) {
  return a === b ? 0 : a > b ? 1 : -1
}
const sortBy: Record<AssetSort, (a: AssetItem, b: AssetItem) => number> = {
  recent: (a, b) => b.updated_at.localeCompare(a.updated_at),
  updatedAsc: (a, b) => a.updated_at.localeCompare(b.updated_at),
  createdDesc: (a, b) => b.created_at.localeCompare(a.created_at),
  oldest: (a, b) => a.created_at.localeCompare(b.created_at),
  cost: (a, b) => compare(cents(b.cost), cents(a.cost)),
  costAsc: (a, b) => compare(cents(a.cost), cents(b.cost)),
  daily: (a, b) => sortBy.dailyAsc(b, a),
  dailyAsc: (a, b) =>
    compare(cents(a.cost) * BigInt(b.holding_days), cents(b.cost) * BigInt(a.holding_days)),
  name: (a, b) => names.compare(a.name, b.name),
}

export function filterAssets(
  inventory: Inventory,
  keyword: string,
  category: string,
  status: AssetStatus | 'all',
  sort: AssetSort,
) {
  const query = keyword.trim().toLocaleLowerCase()
  const categoryNames = new Map(inventory.categories.map(({ id, name }) => [id, name]))
  return inventory.items
    .filter(
      (entry) =>
        (!category || entry.category_id === category) &&
        (status === 'all' || entry.status === status) &&
        [
          entry.name,
          entry.location,
          entry.note,
          ...entry.tags,
          categoryNames.get(entry.category_id),
        ]
          .join(' ')
          .toLocaleLowerCase()
          .includes(query),
    )
    .sort((a, b) => sortBy[sort](a, b) || a.id.localeCompare(b.id))
}
