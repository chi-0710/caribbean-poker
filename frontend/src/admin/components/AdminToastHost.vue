<script setup lang="ts">
import { useAdminToast } from '../composables/useAdminToast'

const { toasts, dismiss } = useAdminToast()

function toastStyle(kind: string) {
  switch (kind) {
    case 'success':
      return 'border-emerald-500/50 bg-emerald-950/95 text-emerald-100'
    case 'error':
      return 'border-rose-500/50 bg-rose-950/95 text-rose-100'
    case 'warning':
      return 'border-amber-500/50 bg-amber-950/95 text-amber-100'
    default:
      return 'border-sky-500/50 bg-slate-900/95 text-slate-100'
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="pointer-events-none fixed right-4 top-4 z-[60] flex w-full max-w-sm flex-col gap-2">
      <div
        v-for="item in toasts"
        :key="item.id"
        class="pointer-events-auto flex items-start justify-between gap-3 rounded-lg border px-4 py-3 text-sm shadow-xl backdrop-blur"
        :class="toastStyle(item.kind)"
      >
        <span class="leading-snug">{{ item.message }}</span>
        <button
          type="button"
          class="shrink-0 text-xs opacity-70 hover:opacity-100"
          @click="dismiss(item.id)"
        >
          ✕
        </button>
      </div>
    </div>
  </Teleport>
</template>
