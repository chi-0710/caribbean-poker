import { existsSync, renameSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv, type Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'

const adminHtmlPath = fileURLToPath(new URL('./admin.html', import.meta.url))
const distAdminDir = fileURLToPath(new URL('./dist-admin', import.meta.url))

function adminHtmlEntryPlugin(): Plugin {
  return {
    name: 'admin-html-entry',
    enforce: 'post',
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        const url = req.url || '/'
        const pathname = url.split('?')[0]
        if (
          pathname === '/' ||
          (!pathname.startsWith('/api/') &&
            !pathname.startsWith('/@') &&
            !pathname.startsWith('/src/') &&
            !pathname.startsWith('/node_modules/') &&
            !pathname.includes('.'))
        ) {
          req.url = '/admin.html'
        }
        next()
      })
    },
    closeBundle() {
      const builtAdminHtml = `${distAdminDir}/admin.html`
      const builtIndexHtml = `${distAdminDir}/index.html`
      if (existsSync(builtAdminHtml)) {
        renameSync(builtAdminHtml, builtIndexHtml)
      }
    },
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const rawBase = (env.VITE_ADMIN_BASE_PATH || '/').trim()
  const base = rawBase.endsWith('/') ? rawBase : `${rawBase}/`

  return {
    base,
    plugins: [vue(), adminHtmlEntryPlugin()],
    server: {
      port: 5174,
      proxy: {
        '/api/admin': {
          target: 'http://127.0.0.1:8002',
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: 'dist-admin',
      emptyOutDir: true,
      rollupOptions: {
        input: adminHtmlPath,
      },
    },
  }
})
