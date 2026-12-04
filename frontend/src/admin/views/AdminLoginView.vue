<script setup lang="ts">
import axios from 'axios'
import { onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import CaptchaField from '../../components/CaptchaField.vue'
import { fetchAdminCaptchaApi } from '../api/adminClient'
import { useAdminToast } from '../composables/useAdminToast'
import { sanitizeAdminRedirectPath } from '../router'
import { useAdminAuthStore } from '../stores/adminAuth'
import { extractApiError } from '../utils/format'

const route = useRoute()
const router = useRouter()
const auth = useAdminAuthStore()
const toast = useAdminToast()

const username = ref('')
const password = ref('')
const captchaRef = ref<InstanceType<typeof CaptchaField> | null>(null)
const captchaId = ref('')
const captchaCode = ref('')
const captchaEnabled = ref(true)
const loading = ref(false)
const errorMessage = ref('')
const rateLimitSeconds = ref(0)

let countdownTimer: number | null = null

function clearCountdown() {
  if (countdownTimer !== null) {
    window.clearInterval(countdownTimer)
    countdownTimer = null
  }
}

function startRateLimitCountdown(seconds: number) {
  clearCountdown()
  if (seconds <= 0) return
  rateLimitSeconds.value = seconds
  countdownTimer = window.setInterval(() => {
    rateLimitSeconds.value -= 1
    if (rateLimitSeconds.value <= 0) {
      rateLimitSeconds.value = 0
      clearCountdown()
    }
  }, 1000)
}

onBeforeUnmount(() => {
  clearCountdown()
})

async function handleSubmit() {
  errorMessage.value = ''
  const trimmedUser = username.value.trim()
  if (!trimmedUser || !password.value) {
    errorMessage.value = '请输入管理员账号和密码'
    return
  }
  if (captchaEnabled.value && captchaCode.value.trim().length < 4) {
    errorMessage.value = '请输入 4 位图形验证码'
    return
  }

  loading.value = true
  try {
    const captchaPayload = captchaEnabled.value
      ? { captchaId: captchaId.value, captchaCode: captchaCode.value.trim() }
      : undefined
    await auth.login(trimmedUser, password.value, captchaPayload)
    toast.success(`欢迎回来，${auth.admin?.display_name || trimmedUser}`)
    const safeRedirect = sanitizeAdminRedirectPath(route.query.redirect)
    if (safeRedirect) {
      await router.replace(safeRedirect)
    } else {
      await router.replace({ name: 'admin-dashboard' })
    }
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 429) {
      const retryHeader = Number(err.response.headers?.['retry-after'] || 0)
      if (Number.isFinite(retryHeader) && retryHeader > 0) {
        startRateLimitCountdown(Math.ceil(retryHeader))
      }
    }
    errorMessage.value = extractApiError(err, '登录失败，请检查账号或密码')
    void captchaRef.value?.refresh({ clearInput: true })
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="flex min-h-screen items-center justify-center bg-slate-950 px-4 py-12">
    <div class="w-full max-w-md">
      <!-- Brand header -->
      <div class="mb-6 text-center">
        <div
          class="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-amber-400 to-amber-600 font-serif text-3xl font-black text-slate-950 shadow-lg shadow-amber-500/20"
        >
          ♠
        </div>
        <h1 class="text-2xl font-bold tracking-tight text-slate-100">加勒比扑克 · 后台管理系统</h1>
        <p class="mt-1.5 text-xs tracking-wider text-slate-400">
          独立管理端口（8002）· 鉴权隔离与操作审计
        </p>
      </div>

      <!-- Card -->
      <div class="admin-card p-6 sm:p-7">
        <form class="space-y-4" @submit.prevent="handleSubmit">
          <div>
            <label for="admin-username" class="mb-1.5 block text-xs font-semibold text-slate-300">
              管理员账号
            </label>
            <input
              id="admin-username"
              v-model="username"
              type="text"
              autocomplete="username"
              class="admin-input w-full"
              placeholder="请输入管理员用户名"
              :disabled="loading"
              autofocus
            />
          </div>

          <div>
            <label for="admin-password" class="mb-1.5 block text-xs font-semibold text-slate-300">
              管理员密码
            </label>
            <input
              id="admin-password"
              v-model="password"
              type="password"
              autocomplete="current-password"
              class="admin-input w-full"
              placeholder="请输入管理员密码"
              :disabled="loading"
            />
          </div>

          <CaptchaField
            ref="captchaRef"
            v-model="captchaCode"
            :fetch-fn="fetchAdminCaptchaApi"
            theme="admin"
            :disabled="loading"
            input-id="admin-captcha-code"
            @update:captcha-id="(id) => (captchaId = id)"
            @enabled-change="(en) => (captchaEnabled = en)"
          />

          <div
            v-if="rateLimitSeconds > 0"
            class="rounded-lg border border-amber-500/40 bg-amber-950/50 px-3.5 py-2.5 text-xs text-amber-200"
          >
            <div class="font-semibold">触发登录安全限流</div>
            <div class="mt-0.5 text-amber-300/90">
              请等待 <span class="font-mono font-bold">{{ rateLimitSeconds }}</span> 秒后再试。
            </div>
          </div>

          <div
            v-if="errorMessage"
            class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3.5 py-2.5 text-xs text-rose-200"
          >
            {{ errorMessage }}
          </div>

          <button
            type="submit"
            class="admin-btn-primary mt-2 w-full !py-2.5"
            :disabled="loading || rateLimitSeconds > 0"
          >
            <span
              v-if="loading"
              class="h-4 w-4 animate-spin rounded-full border-2 border-slate-950 border-t-transparent"
            />
            <span>{{ loading ? '正在验证身份...' : '登录管理后台' }}</span>
          </button>
        </form>

        <div class="mt-5 border-t border-slate-800 pt-4 text-center text-[11px] text-slate-500">
          管理员凭证独立存储（<code class="text-slate-400">caribbean_admin_token</code>），与玩家端完全隔离。
        </div>
      </div>
    </div>
  </div>
</template>
