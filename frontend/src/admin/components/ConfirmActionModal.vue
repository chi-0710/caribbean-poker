<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    description?: string
    confirmText?: string
    danger?: boolean
    loading?: boolean
    error?: string
    /** Whether to display a reason textarea */
    showReason?: boolean
    reasonLabel?: string
    reasonPlaceholder?: string
    reasonRequired?: boolean
    defaultReason?: string
    /** Require explicit secondary confirmation checkbox before submitting */
    requireDoubleConfirm?: boolean
    doubleConfirmLabel?: string
  }>(),
  {
    description: '',
    confirmText: '确认执行',
    danger: true,
    loading: false,
    error: '',
    showReason: true,
    reasonLabel: '操作原因',
    reasonPlaceholder: '请输入操作原因（将记入操作审计日志）',
    reasonRequired: true,
    defaultReason: '',
    requireDoubleConfirm: true,
    doubleConfirmLabel: '我已核对目标信息，确认执行此高风险操作',
  }
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'confirm', payload: { reason: string }): void
}>()

const reason = ref(props.defaultReason)
const confirmed = ref(false)
const localError = ref('')

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      reason.value = props.defaultReason
      confirmed.value = false
      localError.value = ''
    }
  }
)

const canSubmit = computed(() => {
  if (props.loading) return false
  if (props.showReason && props.reasonRequired && !reason.value.trim()) return false
  if (props.requireDoubleConfirm && !confirmed.value) return false
  return true
})

function handleSubmit() {
  localError.value = ''
  const trimmed = reason.value.trim()
  if (props.showReason && props.reasonRequired && !trimmed) {
    localError.value = `请填写${props.reasonLabel}`
    return
  }
  if (props.requireDoubleConfirm && !confirmed.value) {
    localError.value = '请先勾选二次确认选项'
    return
  }
  emit('confirm', { reason: trimmed })
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      @click.self="!loading && emit('close')"
    >
      <div
        class="w-full max-w-lg rounded-xl border bg-slate-900 shadow-2xl"
        :class="danger ? 'border-rose-500/40' : 'border-slate-700'"
      >
        <div class="flex items-start justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div>
            <h3 class="text-base font-bold" :class="danger ? 'text-rose-300' : 'text-slate-100'">
              {{ title }}
            </h3>
            <p v-if="description" class="mt-1 text-xs text-slate-400">{{ description }}</p>
          </div>
          <button
            type="button"
            class="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            :disabled="loading"
            @click="emit('close')"
          >
            ✕
          </button>
        </div>

        <form class="space-y-4 px-5 py-4" @submit.prevent="handleSubmit">
          <slot />

          <div v-if="showReason">
            <label class="mb-1.5 block text-xs font-semibold text-slate-300">
              {{ reasonLabel }}
              <span v-if="reasonRequired" class="text-rose-400">*</span>
              <span v-else class="font-normal text-slate-500">（选填）</span>
            </label>
            <textarea
              v-model="reason"
              rows="3"
              maxlength="255"
              class="admin-input w-full resize-none"
              :placeholder="reasonPlaceholder"
              :disabled="loading"
            />
          </div>

          <label
            v-if="requireDoubleConfirm"
            class="flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2.5 text-xs"
            :class="
              danger
                ? 'border-rose-500/30 bg-rose-950/30 text-rose-200'
                : 'border-amber-500/30 bg-amber-950/20 text-amber-200'
            "
          >
            <input
              v-model="confirmed"
              type="checkbox"
              class="mt-0.5 h-4 w-4 rounded border-slate-600 bg-slate-950 accent-rose-500"
              :disabled="loading"
            />
            <span>{{ doubleConfirmLabel }}</span>
          </label>

          <div
            v-if="error || localError"
            class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
          >
            {{ error || localError }}
          </div>

          <div class="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              class="admin-btn-secondary"
              :disabled="loading"
              @click="emit('close')"
            >
              取消
            </button>
            <button
              type="submit"
              :class="danger ? 'admin-btn-danger' : 'admin-btn-primary'"
              :disabled="!canSubmit"
            >
              <span v-if="loading" class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" />
              {{ confirmText }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </Teleport>
</template>
