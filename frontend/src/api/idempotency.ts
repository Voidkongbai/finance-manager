const pending = new Map<string, string>()
export function reserve(ledger: string, kind: string, payload: unknown) {
  const signature = JSON.stringify([ledger, kind, payload])
  if (!pending.has(signature)) pending.set(signature, `ui-${crypto.randomUUID()}`)
  return { key: pending.get(signature)!, confirm: () => pending.delete(signature) }
}
export function clearPending() {
  pending.clear()
}
