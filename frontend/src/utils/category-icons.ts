export const categoryIcons = [
  { key: 'tag', glyph: '🏷️', label: '通用' },
  { key: 'food', glyph: '🍴', label: '餐饮' },
  { key: 'shopping', glyph: '🛍️', label: '购物' },
  { key: 'transport', glyph: '🚉', label: '交通' },
  { key: 'home', glyph: '🏠', label: '住房' },
  { key: 'health', glyph: '💊', label: '医疗' },
  { key: 'learning', glyph: '📚', label: '学习' },
  { key: 'entertainment', glyph: '🎬', label: '娱乐' },
  { key: 'technology', glyph: '💻', label: '数码' },
  { key: 'utilities', glyph: '💡', label: '水电通信' },
  { key: 'gift', glyph: '🎁', label: '礼物' },
  { key: 'salary', glyph: '💼', label: '工资' },
  { key: 'investment', glyph: '📈', label: '理财' },
  { key: 'travel', glyph: '🧳', label: '旅行' },
] as const

const glyphs = new Map<string, string>(categoryIcons.map(({ key, glyph }) => [key, glyph]))

export function categoryGlyph(icon: string | undefined) {
  return glyphs.get(icon ?? '') ?? categoryIcons[0].glyph
}
