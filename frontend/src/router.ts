import { createRouter, createWebHashHistory } from 'vue-router'
import { auth, ensureSession } from './composables/auth'
import { ledger } from './composables/ledger'
export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/login', component: () => import('./views/LoginView.vue'), meta: { title: '登录' } },
    { path: '/', component: () => import('./views/OverviewView.vue'), meta: { title: '财务概览' } },
    {
      path: '/transactions',
      component: () => import('./views/TransactionsView.vue'),
      meta: { title: '流水记账' },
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
  ],
})
router.beforeEach(async (to, from) => {
  await ensureSession()
  if (ledger.writing && from.fullPath !== to.fullPath) return false
  if (!auth.user && to.path !== '/login') return '/login'
  if (auth.user && to.path === '/login') return '/'
})
