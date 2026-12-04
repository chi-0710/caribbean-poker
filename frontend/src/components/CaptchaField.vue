<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

export interface CaptchaChallengeData {
  captcha_id: string
  image_data: string
  expires_in: number
  scene?: string
  enabled?: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    fetchFn: () => Promise<CaptchaChallengeData>
    theme?: 'casino' | 'admin'
    label?: string
    disabled?: boolean
    autofocus?: boolean
    inputId?: string
  }>(),
  {
    theme: 'casino',
    label: '图形验证码（不区分大小写）',
    disabled: false,
    autofocus: false,
    inputId: undefined,
  }
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
  'update:captchaId': [value: string]
  enabledChange: [enabled: boolean]
}>()

const inputRef = ref<HTMLInputElement | null>(null)
const imageData = ref('')
const loading = ref(false)
const loadError = ref('')
const expired = ref(false)
const enabled = ref(true)
let expiryTimer: number | null = null
let fetchSeq = 0

const isAdminTheme = computed(() => props.theme === 'admin')

function clearExpiryTimer() {
  if (expiryTimer !== null) {
    window.clearTimeout(expiryTimer)
    expiryTimer = null
  }
}

async function focus() {
  await nextTick()
  inputRef.value?.focus()
}

async function refresh(options: { clearInput?: boolean; focus?: boolean } = {}) {
  const { clearInput = false, focus: shouldFocus = false } = options
  if (clearInput) {
    emit('update:modelValue', '')
  }
  fetchSeq += 1
  const seq = fetchSeq
  clearExpiryTimer()
  loading.value = true
  loadError.value = ''
  expired.value = false

  try {
    const res = await props.fetchFn()
    if (seq !== fetchSeq) return
    enabled.value = res.enabled !== false
    emit('enabledChange', enabled.value)
    imageData.value = res.image_data
    emit('update:captchaId', res.captcha_id)
    const ttlMs = Math.max(15_000, (res.expires_in || 120) * 1000)
    expiryTimer = window.setTimeout(() => {
      if (seq === fetchSeq) {
        expired.value = true
      }
    }, ttlMs)
    if (shouldFocus) {
      await focus()
    }
  } catch {
    if (seq !== fetchSeq) return
    loadError.value = '加载失败，点击重试'
    emit('update:captchaId', '')
  } finally {
    if (seq === fetchSeq) {
      loading.value = false
    }
  }
}

function handleInput(event: Event) {
  const inputEl = event.target as HTMLInputElement
  const cleaned = inputEl.value.replace(/[^a-zA-Z0-9]/g, '').toUpperCase().slice(0, 4)
  if (inputEl.value !== cleaned) {
    inputEl.value = cleaned
  }
  emit('update:modelValue', cleaned)
}

watch(
  () => props.fetchFn,
  () => {
    void refresh({ clearInput: true })
  }
)

onMounted(() => {
  void refresh({ clearInput: false, focus: props.autofocus })
})

onBeforeUnmount(() => {
  clearExpiryTimer()
})

defineExpose({
  refresh,
  focus,
  isEnabled: enabled,
})
</script>

<template>
  <div v-if="enabled">
    <div class="flex items-center justify-between mb-1.5">
      <label
        :for="inputId"
        class="block text-xs font-semibold"
        :class="isAdminTheme ? 'text-slate-300' : 'text-slate-300'"
      >
        {{ label }}
      </label>
      <button
        type="button"
        :disabled="loading || disabled"
        class="text-[11px] font-semibold transition-colors disabled:opacity-50"
        :class="
          isAdminTheme
            ? 'text-amber-400/90 hover:text-amber-300'
            : 'text-amber-300/85 hover:text-amber-200'
        "
        @click="refresh({ clearInput: true, focus: true })"
      >
        {{ loading ? '刷新中…' : '↻ 换一张' }}
      </button>
    </div>

    <div class="flex items-stretch gap-2.5">
      <input
        :id="inputId"
        ref="inputRef"
        :value="modelValue"
        type="text"
        required
        minlength="4"
        maxlength="4"
        autocomplete="off"
        autocapitalize="characters"
        spellcheck="false"
        placeholder="4位验证码"
        :disabled="disabled"
        class="flex-1 min-w-0 font-mono font-bold tracking-[0.26em] text-center uppercase"
        :class="
          isAdminTheme
            ? 'admin-input !py-2.5 text-sm'
            : 'input-field px-3 py-2.5 text-sm'
        "
        @input="handleInput"
      />

      <button
        type="button"
        :disabled="loading || disabled"
        title="看不清？点击刷新验证码"
        class="group relative shrink-0 w-[144px] h-[46px] rounded-xl overflow-hidden border transition-all flex items-center justify-center select-none disabled:opacity-60"
        :class="
          isAdminTheme
            ? 'bg-slate-900 border-slate-700 hover:border-amber-400/60'
            : 'bg-black/50 border-amber-400/35 hover:border-amber-300/80 shadow-inner'
        "
        @click="refresh({ clearInput: true, focus: true })"
      >
        <img
          v-if="imageData && !loadError"
          :src="imageData"
          alt="图形验证码"
          class="w-full h-full object-cover"
          :class="[loading ? 'opacity-40' : '', expired ? 'opacity-35 grayscale' : '']"
          draggable="false"
        />
        <span v-else-if="loadError" class="text-[11px] text-rose-300 font-semibold px-2 text-center">
          {{ loadError }}
        </span>
        <span
          v-else
          class="w-4 h-4 rounded-full border-2 border-amber-300 border-t-transparent animate-spin"
        />

        <!-- Expired overlay -->
        <span
          v-if="expired && !loading && !loadError"
          class="absolute inset-0 bg-black/65 flex items-center justify-center text-[11px] font-bold text-amber-200"
        >
          已过期 · 点此刷新
        </span>

        <!-- Hover refresh overlay -->
        <span
          v-else-if="imageData && !loading && !loadError"
          class="pointer-events-none absolute inset-0 bg-black/55 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center text-[11px] font-bold text-amber-200"
        >
          ↻ 点击刷新
        </span>
      </button>
    </div>
  </div>
</template>
