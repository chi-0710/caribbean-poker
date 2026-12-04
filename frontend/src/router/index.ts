import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const AuthView = () => import('../views/AuthView.vue')
const HistoryView = () => import('../views/HistoryView.vue')
const LobbyView = () => import('../views/LobbyView.vue')
const RoomView = () => import('../views/RoomView.vue')

/**
 * Validate redirect targets to prevent open redirects.
 * Only allows same-origin relative paths starting with a single '/'.
 */
export function sanitizeRedirectPath(raw: unknown): string | null {
  if (typeof raw !== 'string') return null
  if (!raw.startsWith('/') || raw.startsWith('//')) return null
  if (raw.includes('\\') || /[\u0000-\u001f\u007f]/.test(raw)) return null
  if (/^\/auth(?:$|[/?#])/.test(raw)) return null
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
    { path: '/auth', name: 'auth', component: AuthView, meta: { guestOnly: true } },
    { path: '/', name: 'lobby', component: LobbyView, meta: { requiresAuth: true } },
    { path: '/room/:id', name: 'room', component: RoomView, meta: { requiresAuth: true } },
    { path: '/history', name: 'history', component: HistoryView, meta: { requiresAuth: true } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.init()
  if (to.meta.requiresAuth && !auth.isAuthenticated) {
    const safeRedirect = sanitizeRedirectPath(to.fullPath)
    if (safeRedirect && safeRedirect !== '/') {
      return { name: 'auth', query: { redirect: safeRedirect } }
    }
    return { name: 'auth' }
  }
  if (to.meta.guestOnly && auth.isAuthenticated) {
    const safeRedirect = sanitizeRedirectPath(to.query.redirect)
    if (safeRedirect) {
      return safeRedirect
    }
    return { name: 'lobby' }
  }
})

export default router
