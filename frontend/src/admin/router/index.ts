import { createRouter, createWebHistory } from 'vue-router'
import AdminLayout from '../layouts/AdminLayout.vue'
import { useAdminAuthStore } from '../stores/adminAuth'
import AdminLoginView from '../views/AdminLoginView.vue'
import AuditLogsView from '../views/AuditLogsView.vue'
import ChipLogsView from '../views/ChipLogsView.vue'
import DashboardView from '../views/DashboardView.vue'
import RoomsView from '../views/RoomsView.vue'
import RoundsView from '../views/RoundsView.vue'
import UsersView from '../views/UsersView.vue'

export function sanitizeAdminRedirectPath(raw: unknown): string | null {
  if (typeof raw !== 'string') return null
  if (!raw.startsWith('/') || raw.startsWith('//')) return null
  if (raw.includes('\\') || /[\u0000-\u001f\u007f]/.test(raw)) return null
  if (/^\/login(?:$|[/?#])/.test(raw)) return null
  if (typeof window !== 'undefined') {
    try {
      const resolved = new URL(raw, window.location.origin)
      if (resolved.origin !== window.location.origin) return null
    } catch {
      return null
    }
  }
  return raw
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/login',
      name: 'admin-login',
      component: AdminLoginView,
      meta: { guestOnly: true, title: '管理员登录' },
    },
    {
      path: '/',
      component: AdminLayout,
      meta: { requiresAuth: true },
      children: [
        {
          path: '',
          name: 'admin-dashboard',
          component: DashboardView,
          meta: { title: '监控总览' },
        },
        {
          path: 'users',
          name: 'admin-users',
          component: UsersView,
          meta: { title: '用户与筹码管理' },
        },
        {
          path: 'rooms',
          name: 'admin-rooms',
          component: RoomsView,
          meta: { title: '房间与实时牌桌' },
        },
        {
          path: 'rounds',
          name: 'admin-rounds',
          component: RoundsView,
          meta: { title: '对局记录检索' },
        },
        {
          path: 'chip-logs',
          name: 'admin-chip-logs',
          component: ChipLogsView,
          meta: { title: '筹码流水账本' },
        },
        {
          path: 'audit-logs',
          name: 'admin-audit-logs',
          component: AuditLogsView,
          meta: { title: '操作审计日志' },
        },
      ],
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAdminAuthStore()
  await auth.init()

  const requiresAuth = to.matched.some((record) => record.meta.requiresAuth)
  const guestOnly = to.matched.some((record) => record.meta.guestOnly)

  if (requiresAuth && !auth.isAuthenticated) {
    const safeRedirect = sanitizeAdminRedirectPath(to.fullPath)
    if (safeRedirect && safeRedirect !== '/') {
      return { name: 'admin-login', query: { redirect: safeRedirect } }
    }
    return { name: 'admin-login' }
  }

  if (guestOnly && auth.isAuthenticated) {
    const safeRedirect = sanitizeAdminRedirectPath(to.query.redirect)
    if (safeRedirect) return safeRedirect
    return { name: 'admin-dashboard' }
  }
})

router.afterEach((to) => {
  const pageTitle = typeof to.meta.title === 'string' ? to.meta.title : '后台管理'
  document.title = `${pageTitle} · 加勒比扑克后台`
})

export default router
