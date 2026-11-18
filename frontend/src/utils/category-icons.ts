export const defaultIcon = { key: 'tag', glyph: '🏷️', label: '通用' }

export const categoryIconGroups = [
  {
    label: '餐饮食品',
    icons: [
      { key: 'food', glyph: '🍴', label: '餐饮' },
      { key: 'takeout', glyph: '🥡', label: '外卖' },
      { key: 'coffee', glyph: '☕', label: '咖啡' },
      { key: 'snacks', glyph: '🍿', label: '零食' },
      { key: 'fruit', glyph: '🍎', label: '水果' },
      { key: 'groceries', glyph: '🥬', label: '买菜' },
      { key: 'drinks', glyph: '🧋', label: '饮品' },
      { key: 'bakery', glyph: '🥐', label: '面包甜点' },
    ],
  },
  {
    label: '交通出行',
    icons: [
      { key: 'transport', glyph: '🚉', label: '交通' },
      { key: 'bus', glyph: '🚌', label: '公交' },
      { key: 'car', glyph: '🚗', label: '汽车' },
      { key: 'fuel', glyph: '⛽', label: '加油' },
      { key: 'parking', glyph: '🅿️', label: '停车' },
      { key: 'taxi', glyph: '🚕', label: '打车' },
      { key: 'travel', glyph: '🧳', label: '旅行' },
    ],
  },
  {
    label: '居家购物',
    icons: [
      { key: 'home', glyph: '🏠', label: '住房' },
      { key: 'rent', glyph: '🔑', label: '房租' },
      { key: 'utilities', glyph: '💡', label: '水电通信' },
      { key: 'household', glyph: '🧻', label: '日用品' },
      { key: 'furniture', glyph: '🛋️', label: '家具' },
      { key: 'repairs', glyph: '🔧', label: '维修' },
      { key: 'cleaning', glyph: '🧹', label: '清洁' },
      { key: 'phone', glyph: '📱', label: '话费' },
      { key: 'shopping', glyph: '🛍️', label: '购物' },
      { key: 'clothing', glyph: '👕', label: '服饰' },
      { key: 'technology', glyph: '💻', label: '数码' },
    ],
  },
  {
    label: '健康与生活',
    icons: [
      { key: 'health', glyph: '💊', label: '医疗' },
      { key: 'fitness', glyph: '🏋️', label: '运动健身' },
      { key: 'beauty', glyph: '💄', label: '美容护理' },
      { key: 'pet', glyph: '🐾', label: '宠物' },
      { key: 'gift', glyph: '🎁', label: '礼物' },
      { key: 'charity', glyph: '🤝', label: '公益捐赠' },
    ],
  },
  {
    label: '学习与娱乐',
    icons: [
      { key: 'learning', glyph: '📚', label: '学习' },
      { key: 'entertainment', glyph: '🎬', label: '娱乐' },
      { key: 'subscription', glyph: '🔔', label: '订阅' },
      { key: 'gaming', glyph: '🎮', label: '游戏' },
      { key: 'music', glyph: '🎵', label: '音乐' },
      { key: 'tickets', glyph: '🎟️', label: '演出门票' },
    ],
  },
  {
    label: '收入与财务',
    icons: [
      { key: 'salary', glyph: '💼', label: '工资' },
      { key: 'bonus', glyph: '🏆', label: '奖金' },
      { key: 'reimbursement', glyph: '🧾', label: '报销' },
      { key: 'freelance', glyph: '🛠️', label: '兼职' },
      { key: 'investment', glyph: '📈', label: '理财' },
      { key: 'interest', glyph: '🪙', label: '利息' },
      { key: 'insurance', glyph: '🛡️', label: '保险' },
    ],
  },
]

const categoryIcons = [defaultIcon, ...categoryIconGroups.flatMap(({ icons }) => icons)]
const glyphs = new Map<string, string>(categoryIcons.map(({ key, glyph }) => [key, glyph]))

export function categoryGlyph(icon: string | undefined) {
  return glyphs.get(icon ?? '') ?? defaultIcon.glyph
}
