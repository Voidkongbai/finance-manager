export interface InlineSpan {
  type: 'text' | 'bold' | 'code' | 'link'
  text: string
  href?: string
}

function safeHref(raw: string): string | null {
  const cleaned = raw.trim()
  if (!/^https?:\/\/[^\s<>]+$/i.test(cleaned)) return null
  try {
    const url = new URL(cleaned)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
    return url.toString()
  } catch {
    return null
  }
}

export type MarkdownBlock =
  | { type: 'heading'; level: number; spans: InlineSpan[] }
  | { type: 'paragraph'; spans: InlineSpan[] }
  | { type: 'list'; ordered: boolean; items: InlineSpan[][] }
  | { type: 'code'; lang: string; code: string }
  | { type: 'table'; headers: InlineSpan[][]; rows: InlineSpan[][][] }

export function parseInline(text: string): InlineSpan[] {
  const spans: InlineSpan[] = []
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|\[([^\]\n]+)\]\(([^)\s]+)\))/g
  let last = 0
  let match: RegExpExecArray | null
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) spans.push({ type: 'text', text: text.slice(last, match.index) })
    const token = match[0]
    if (token.startsWith('`')) spans.push({ type: 'code', text: token.slice(1, -1) })
    else if (token.startsWith('**')) spans.push({ type: 'bold', text: token.slice(2, -2) })
    else {
      const href = safeHref(match[3] || '')
      if (href) spans.push({ type: 'link', text: match[2] || href, href })
      else spans.push({ type: 'text', text: token })
    }
    last = match.index + token.length
  }
  if (last < text.length) spans.push({ type: 'text', text: text.slice(last) })
  return spans.length ? spans : [{ type: 'text', text: '' }]
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function isTableSeparator(line: string): boolean {
  return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(line.trim())
}

export function parseMarkdown(source: string): MarkdownBlock[] {
  const lines = source.replace(/\r\n/g, '\n').split('\n')
  const blocks: MarkdownBlock[] = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i++
      continue
    }

    if (line.trim().startsWith('```')) {
      const lang = line.trim().slice(3).trim()
      const codeLines: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i++
      }
      if (i < lines.length) i++
      blocks.push({ type: 'code', lang, code: codeLines.join('\n') })
      continue
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/)
    if (heading) {
      blocks.push({
        type: 'heading',
        level: heading[1].length,
        spans: parseInline(heading[2].trim()),
      })
      i++
      continue
    }

    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(line).map(parseInline)
      i += 2
      const rows: InlineSpan[][][] = []
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        rows.push(splitTableRow(lines[i]).map(parseInline))
        i++
      }
      blocks.push({ type: 'table', headers, rows })
      continue
    }

    const ulMatch = line.match(/^\s*[-*•]\s+(.*)$/)
    if (ulMatch) {
      const items: InlineSpan[][] = []
      while (i < lines.length) {
        const m = lines[i].match(/^\s*[-*•]\s+(.*)$/)
        if (!m) break
        items.push(parseInline(m[1]))
        i++
      }
      blocks.push({ type: 'list', ordered: false, items })
      continue
    }

    const olMatch = line.match(/^\s*\d+[.)]\s+(.*)$/)
    if (olMatch) {
      const items: InlineSpan[][] = []
      while (i < lines.length) {
        const m = lines[i].match(/^\s*\d+[.)]\s+(.*)$/)
        if (!m) break
        items.push(parseInline(m[1]))
        i++
      }
      blocks.push({ type: 'list', ordered: true, items })
      continue
    }

    const para: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith('```') &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !/^\s*[-*•]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i]) &&
      !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      para.push(lines[i])
      i++
    }
    blocks.push({ type: 'paragraph', spans: parseInline(para.join('\n')) })
  }

  return blocks
}
