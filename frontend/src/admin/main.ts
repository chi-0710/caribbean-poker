import { createPinia } from 'pinia'
import { createApp } from 'vue'
import App from './App.vue'
import { registerAdminUnauthorizedHandler } from './api/adminClient'
import router, { sanitizeAdminRedirectPath } from './router'
import { useAdminAuthStore } from './stores/adminAuth'
import './styles/admin.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

registerAdminUnauthorizedHandler(() => {
  const auth = useAdminAuthStore(pinia)
  auth.clearLocalSession()
  if (router.currentRoute.value.name !== 'admin-login') {
    const safeRedirect = sanitizeAdminRedirectPath(router.currentRoute.value.fullPath)
    if (safeRedirect && safeRedirect !== '/') {
      void router.push({ name: 'admin-login', query: { redirect: safeRedirect } })
    } else {
      void router.push({ name: 'admin-login' })
    }
  }
})

app.mount('#app')
