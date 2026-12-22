import { createRouter, createWebHashHistory } from 'vue-router'
import { auth, ensureSession } from './composables/auth'
import { ledger } from './composables/ledger'

const loadCalendarView = () => import('./views/CalendarView.vue')
const loadRecordView = () => import('./views/RecordView.vue')
const loadOverviewView = () => import('./views/OverviewView.vue')
const loadTransactionsView = () => import('./views/TransactionsView.vue')

let prefetchedCommon = false
export function prefetchCommonViews() {
  if (prefetchedCommon || !import.meta.env.PROD) return
  prefetchedCommon = true
  void Promise.allSettled([
    loadCalendarView(),
    loadRecordView(),
    loadOverviewView(),
    loadTransactionsView(),
  ])
}

export const router = createRouter({
  history: createWebHashHistory(),
  scrollBehavior(to, from) {
    if (to.path !== from.path) return { top: 0 }
  },
  routes: [
    { path: '/login', component: () => import('./views/LoginView.vue'), meta: { title: '登录' } },
    {
      path: '/',
      component: () => import('./views/DashboardView.vue'),
      meta: { title: '账本概览' },
    },
    {
      path: '/statistics',
      component: loadOverviewView,
      meta: { title: '收支统计' },
    },
    {
      path: '/calendar',
      component: loadCalendarView,
      meta: { title: '记账日历' },
    },
    {
      path: '/record',
      component: loadRecordView,
      meta: { title: '记一笔' },
    },
    {
      path: '/recurring',
      component: () => import('./views/RecurringBillsView.vue'),
      meta: { title: '周期账单' },
    },
    {
      path: '/assets',
      component: () => import('./views/PhysicalAssetsView.vue'),
      meta: { title: '实物资产' },
    },
    { path: '/more', component: () => import('./views/MoreView.vue'), meta: { title: '我的' } },
    {
      path: '/transactions',
      component: loadTransactionsView,
      meta: { title: '流水账单' },
    },
    {
      path: '/accounts',
      component: () => import('./views/AccountsView.vue'),
      meta: { title: '资金账户' },
    },
    {
      path: '/categories',
      component: () => import('./views/CategoriesView.vue'),
      meta: { title: '收支分类' },
    },
    {
      path: '/excel',
      component: () => import('./views/ExcelView.vue'),
      meta: { title: '导入与导出' },
    },
    {
      path: '/security',
      component: () => import('./views/SecurityView.vue'),
      meta: { title: '个人安全' },
    },
    {
      path: '/agent',
      component: () => import('./views/AgentView.vue'),
      meta: { title: 'AI 助手' },
    },
  ],
})
router.beforeEach(async (to, from) => {
  await ensureSession(to.path)
  if (ledger.writing && from.fullPath !== to.fullPath) return false
  if (!auth.user && to.path !== '/login') return '/login'
  if (auth.user && to.path === '/login') return '/'
})
router.afterEach((to) => {
  document.title = to.meta.title ? `${String(to.meta.title)} · 账与本` : '账与本 · 财务管理'
})
