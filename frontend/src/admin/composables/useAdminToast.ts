import { ref } from 'vue'

export interface AdminToast {
  id: number
  kind: 'success' | 'error' | 'info' | 'warning'
  message: string
}

const toasts = ref<AdminToast[]>([])
let nextId = 1

export function useAdminToast() {
  function push(message: string, kind: AdminToast['kind'] = 'info', durationMs = 3600) {
    const id = nextId++
    toasts.value.push({ id, kind, message })
    window.setTimeout(() => {
      dismiss(id)
    }, durationMs)
  }

  function dismiss(id: number) {
    toasts.value = toasts.value.filter((t) => t.id !== id)
  }

  return {
    toasts,
    dismiss,
    success: (msg: string) => push(msg, 'success'),
    error: (msg: string) => push(msg, 'error', 5000),
    info: (msg: string) => push(msg, 'info'),
    warning: (msg: string) => push(msg, 'warning', 4500),
  }
}
