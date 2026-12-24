import type { AccountIdentity } from '../types'
export function dateKey(date = new Date()) {
  return [
    String(date.getFullYear()).padStart(4, '0'),
    String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0'),
  ].join('-')
}

export function timeKey(date = new Date()) {
  return [
    String(date.getHours()).padStart(2, '0'),
    String(date.getMinutes()).padStart(2, '0'),
  ].join(':')
}

export function validDateKey(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000'))
    return false
  const date = new Date(value + 'T12:00:00')
  return !Number.isNaN(date.getTime()) && dateKey(date) === value
}

export function cents(value: string) {
  return BigInt(value.replace('.', ''))
}

export function decimal(value: bigint) {
  const sign = value < 0n ? '-' : ''
  const digits = (value < 0n ? -value : value).toString().padStart(3, '0')
  return sign + digits.slice(0, -2) + '.' + digits.slice(-2)
}

export function money(value: string) {
  return value.replace(/\B(?=(\d{3})+\.)/g, ',')
}

// Convert only the bounded ratio for drawing, leaving currency totals in integer cents.
export function percent(value: bigint, maximum: bigint) {
  const magnitude = value < 0n ? -value : value
  return maximum > 0n ? Number((magnitude * 1000n) / maximum) / 10 : 0
}

export function calendarAmount(value: bigint) {
  const magnitude = value < 0n ? -value : value
  if (magnitude < 100_000n) return decimal(magnitude)
  const unit =
    magnitude >= 9_999_500_000n ? 10_000_000_000n : magnitude >= 995_000n ? 1_000_000n : 100_000n
  const label = unit === 10_000_000_000n ? '亿' : unit === 1_000_000n ? '万' : '千'
  const tenths = (magnitude * 10n + unit / 2n) / unit
  const fraction = tenths % 10n
  return String(tenths / 10n) + (fraction ? '.' + fraction : '') + label
}

export function accountLabels(rows: AccountIdentity[]) {
  const counts = new Map<string, number>()
  for (const row of rows) {
    const key = JSON.stringify([row.name, row.type])
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  return new Map(
    rows.map((row) => [
      row.id,
      (counts.get(JSON.stringify([row.name, row.type])) ?? 0) > 1
        ? `${row.name} · ${row.origin_ledger_name} / ${row.origin_external_key}`
        : row.name,
    ]),
  )
}
