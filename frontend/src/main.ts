import { createPinia } from 'pinia'
import { createApp } from 'vue'
import App from './App.vue'
import { registerUnauthorizedHandler } from './api/client'
import router, { sanitizeRedirectPath } from './router'
import { useAuthStore } from './stores/auth'
import './style.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

registerUnauthorizedHandler((reason?: string) => {
  const auth = useAuthStore(pinia)
  void auth.logout({ notifyServer: false })
  if (reason) {
    auth.setSessionNotice(reason)
  }
  if (router.currentRoute.value.name !== 'auth') {
    const safeRedirect = sanitizeRedirectPath(router.currentRoute.value.fullPath)
    if (!reason && safeRedirect && safeRedirect !== '/') {
      void router.push({ name: 'auth', query: { redirect: safeRedirect } })
    } else {
      void router.push({ name: 'auth' })
    }
  }
})

app.mount('#app')
