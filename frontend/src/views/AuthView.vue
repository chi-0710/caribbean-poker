<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchCaptchaApi } from '../api/client'
import CaptchaField from '../components/CaptchaField.vue'
import FloatingSuits from '../components/FloatingSuits.vue'
import PlayingCard from '../components/PlayingCard.vue'
import { sanitizeRedirectPath } from '../router'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const safeRedirect = computed(() => sanitizeRedirectPath(route.query.redirect))
const redirectRoomId = computed(() => {
  if (!safeRedirect.value) return null
  const match = /^\/room\/(\d+)(?:$|[/?#])/.exec(safeRedirect.value)
  return match ? match[1] : null
})

const mode = ref<'login' | 'register'>('login')
const username = ref('')
const nickname = ref('')
const password = ref('')
const confirmPassword = ref('')
const showPassword = ref(false)
const showConfirmPassword = ref(false)
const loading = ref(false)
const guestLoading = ref(false)
const errorMsg = ref('')
const isRateLimited = ref(false)
const errorKey = ref(0)

// Main form CAPTCHA (login / register)
const captchaRef = ref<InstanceType<typeof CaptchaField> | null>(null)
const captchaId = ref('')
const captchaCode = ref('')
const captchaEnabled = ref(true)
const authCaptchaFetcher = computed(() => {
  const currentScene = mode.value
  return () => fetchCaptchaApi(currentScene)
})

// Guest trial CAPTCHA modal
const showGuestModal = ref(false)
const guestCaptchaRef = ref<InstanceType<typeof CaptchaField> | null>(null)
const guestCaptchaId = ref('')
const guestCaptchaCode = ref('')
const guestCaptchaEnabled = ref(true)
const guestModalError = ref('')
const fetchGuestCaptcha = () => fetchCaptchaApi('guest')

const heroCards = ['AS', 'KH', 'QD', 'JC', 'TS']

const INVISIBLE_CHAR_RE = /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\ufeff]/
const SPACE_OR_CTRL_RE = /[\s\u0000-\u001f\u007f-\u009f]/

function utf8ByteLength(str: string): number {
  return new TextEncoder().encode(str).length
}

/** Real-time password checks aligned with backend security policy. */
const pwdChecks = computed(() => {
  const pwd = password.value
  const uname = username.value.trim().toLowerCase()
  const bytes = utf8ByteLength(pwd)
  return {
    lengthOk: pwd.length >= 8 && pwd.length <= 64 && bytes <= 72,
    hasLetter: /[A-Za-z]/.test(pwd),
    hasDigit: /\d/.test(pwd),
    noSpaceOrCtrl: pwd.length > 0 && !SPACE_OR_CTRL_RE.test(pwd),
    notSameAsUser: pwd.length > 0 && (!uname || pwd.toLowerCase() !== uname),
    hasSpecial: /[^A-Za-z0-9]/.test(pwd),
    hasMixedCase: /[a-z]/.test(pwd) && /[A-Z]/.test(pwd),
  }
})

const passwordStrength = computed(() => {
  const pwd = password.value
  if (!pwd) return { score: 0, label: '待输入', textClass: 'text-slate-500', barClass: 'bg-slate-700' }
  const c = pwdChecks.value
  let score = 0
  if (c.lengthOk) score += 1
  if (c.hasLetter && c.hasDigit) score += 1
  if (pwd.length >= 12 || c.hasMixedCase) score += 1
  if (c.hasSpecial && c.lengthOk && c.noSpaceOrCtrl && c.notSameAsUser) score += 1

  if (!c.lengthOk || !c.hasLetter || !c.hasDigit || !c.noSpaceOrCtrl || !c.notSameAsUser) {
    return {
      score: Math.min(score, 1) || 1,
      label: '需完善',
      textClass: 'text-rose-300',
      barClass: 'bg-rose-500',
    }
  }
  if (score <= 2) {
    return { score: 2, label: '中等', textClass: 'text-amber-300', barClass: 'bg-amber-400' }
  }
  if (score === 3) {
    return { score: 3, label: '较强', textClass: 'text-emerald-300', barClass: 'bg-emerald-400' }
  }
  return { score: 4, label: '极强', textClass: 'text-emerald-200', barClass: 'bg-gradient-to-r from-emerald-400 to-teal-300' }
})

const confirmMatches = computed(
  () => confirmPassword.value.length > 0 && confirmPassword.value === password.value
)

function setError(msg: string, rateLimited = false) {
  errorMsg.value = msg
  isRateLimited.value = rateLimited
  errorKey.value += 1
}

function switchMode(m: 'login' | 'register') {
  mode.value = m
  errorMsg.value = ''
  isRateLimited.value = false
}

onMounted(() => {
  const notice = auth.consumeSessionNotice()
  if (notice) {
    setError(notice)
  }
})

async function handleSubmit() {
  errorMsg.value = ''
  isRateLimited.value = false
  const trimmedUser = username.value.trim()
  const trimmedNick = nickname.value.trim()

  if (mode.value === 'register') {
    if (!/^[a-zA-Z0-9_]{3,30}$/.test(trimmedUser)) {
      setError('用户名只能包含字母、数字和下划线，长度 3~30 位')
      return
    }
    if (!trimmedNick || trimmedNick.length > 30 || INVISIBLE_CHAR_RE.test(trimmedNick)) {
      setError('请输入 1~30 位有效玩家昵称（不可含不可见或控制字符）')
      return
    }
    if (!pwdChecks.value.lengthOk) {
      setError('密码长度需为 8~64 位（且不超过 72 字节）')
      return
    }
    if (!pwdChecks.value.hasLetter || !pwdChecks.value.hasDigit) {
      setError('密码必须同时包含至少 1 个英文字母和 1 个数字')
      return
    }
    if (!pwdChecks.value.noSpaceOrCtrl) {
      setError('密码不能包含空格或控制字符')
      return
    }
    if (!pwdChecks.value.notSameAsUser) {
      setError('密码不能与用户名相同')
      return
    }
    if (password.value !== confirmPassword.value) {
      setError('两次输入的密码不一致')
      return
    }
  } else if (!trimmedUser || !password.value) {
    setError('请输入用户名和密码')
    return
  }

  if (captchaEnabled.value && captchaCode.value.trim().length < 4) {
    setError('请输入 4 位图形验证码')
    return
  }

  loading.value = true
  try {
    const captchaPayload = captchaEnabled.value
      ? { captchaId: captchaId.value, captchaCode: captchaCode.value.trim() }
      : undefined
    if (mode.value === 'login') {
      await auth.login(trimmedUser, password.value, captchaPayload)
    } else {
      await auth.register(trimmedUser, trimmedNick, password.value, captchaPayload)
    }
    const target = sanitizeRedirectPath(route.query.redirect)
    if (target) {
      await router.replace(target)
    } else {
      await router.push({ name: 'lobby' })
    }
  } catch (err: unknown) {
    const response = (err as { response?: { status?: number; data?: { detail?: string | { msg?: string }[] } } })?.response
    const status = response?.status
    const resp = response?.data?.detail
    const is429 = status === 429
    if (Array.isArray(resp)) {
      setError(resp.map((i) => i.msg).join('；'), is429)
    } else {
      setError(resp || (is429 ? '登录尝试过于频繁，请稍后再试' : '请求失败，请检查输入信息'), is429)
    }
    // Single-use CAPTCHA is consumed on every attempt; automatically fetch a fresh one
    void captchaRef.value?.refresh({ clearInput: true })
  } finally {
    loading.value = false
  }
}

function openGuestModal() {
  if (loading.value || guestLoading.value) return
  guestModalError.value = ''
  guestCaptchaId.value = ''
  guestCaptchaCode.value = ''
  showGuestModal.value = true
}

async function handleGuestPlay() {
  if (loading.value || guestLoading.value) return
  guestModalError.value = ''
  if (guestCaptchaEnabled.value && guestCaptchaCode.value.trim().length < 4) {
    guestModalError.value = '请输入 4 位图形验证码'
    return
  }
  guestLoading.value = true
  try {
    const captchaPayload = guestCaptchaEnabled.value
      ? { captchaId: guestCaptchaId.value, captchaCode: guestCaptchaCode.value.trim() }
      : undefined
    await auth.guestLogin(captchaPayload)
    showGuestModal.value = false
    const target = sanitizeRedirectPath(route.query.redirect)
    if (target) {
      await router.replace(target)
    } else {
      await router.push({ name: 'lobby' })
    }
  } catch (err: unknown) {
    const response = (err as { response?: { status?: number; data?: { detail?: string } } })?.response
    const status = response?.status
    const detail = response?.data?.detail
    const is429 = status === 429
    guestModalError.value = detail || (is429 ? '操作过于频繁，请稍后再试' : '游客试玩验证失败，请重试')
    void guestCaptchaRef.value?.refresh({ clearInput: true, focus: true })
  } finally {
    guestLoading.value = false
  }
}
</script>

<template>
  <div class="relative min-h-screen casino-bg flex items-center justify-center p-4 overflow-hidden">
    <FloatingSuits :count="20" />

    <!-- Ambient VIP spotlight behind auth card -->
    <div
      class="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[560px] h-[560px] rounded-full bg-[radial-gradient(circle,rgba(251,191,36,0.12)_0%,rgba(16,185,129,0.08)_42%,transparent_72%)] blur-2xl"
      aria-hidden="true"
    />

    <div class="relative w-full max-w-md z-10">
      <!-- Fanned hero cards -->
      <div class="relative h-28 mb-2 flex justify-center pointer-events-none" aria-hidden="true">
        <div
          v-for="(c, i) in heroCards"
          :key="c"
          class="absolute bottom-0 origin-bottom transition-transform"
          :style="{ transform: `rotate(${(i - 2) * 12}deg) translateY(${Math.abs(i - 2) * 6}px)` }"
        >
          <PlayingCard :code="c" size="md" :deal-index="i" />
        </div>
      </div>

      <div class="glass-panel gold-border rounded-3xl p-7 sm:p-8 animate-fade-up shadow-[0_25px_70px_rgba(0,0,0,0.75)]" style="animation-delay: 0.12s">
        <!-- Royal Lounge Badge -->
        <div class="flex justify-center mb-3">
          <span class="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-amber-400/10 border border-amber-400/35 text-[10px] font-bold tracking-[0.25em] text-amber-200/90">
            <span>♠</span> ROYAL CASINO LOUNGE <span>♦</span>
          </span>
        </div>

        <div class="text-center mb-6">
          <h1 class="text-3xl font-display font-black tracking-wider text-gold-gradient">加勒比扑克</h1>
          <p class="text-[11px] tracking-[0.35em] text-amber-200/60 mt-1">CARIBBEAN STUD POKER</p>
          <p class="text-xs text-slate-400 mt-2">1 庄 + 6 闲 · 实时同步 · 最高 100:1 皇家同花顺赔率</p>
          <div
            v-if="redirectRoomId"
            class="mt-3 inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-[11px] font-semibold text-emerald-200"
          >
            <span>🔗</span>
            <span>登录后将直达房间 #{{ redirectRoomId }}</span>
          </div>
        </div>

        <!-- Mode Switcher with sliding indicator -->
        <div class="relative grid grid-cols-2 p-1 bg-black/45 border border-white/10 rounded-xl mb-6">
          <span
            class="absolute top-1 bottom-1 left-1 w-[calc(50%-4px)] rounded-lg shadow-lg transition-all duration-500 [transition-timing-function:cubic-bezier(0.34,1.4,0.64,1)]"
            :class="mode === 'login' ? 'translate-x-0 bg-gradient-to-b from-emerald-400 to-emerald-600' : 'translate-x-full bg-gradient-to-b from-amber-300 to-amber-500'"
          />
          <button
            type="button"
            class="relative py-2 rounded-lg text-sm font-bold transition-colors duration-300"
            :class="mode === 'login' ? 'text-slate-950' : 'text-slate-400 hover:text-white'"
            @click="switchMode('login')"
          >
            账号登录
          </button>
          <button
            type="button"
            class="relative py-2 rounded-lg text-sm font-bold transition-colors duration-300"
            :class="mode === 'register' ? 'text-slate-950' : 'text-slate-400 hover:text-white'"
            @click="switchMode('register')"
          >
            注册新账号
          </button>
        </div>

        <form class="space-y-4" @submit.prevent="handleSubmit">
          <div>
            <label class="block text-xs font-semibold text-slate-300 mb-1.5">用户名（字母/数字/下划线）</label>
            <input
              v-model="username"
              type="text"
              required
              minlength="3"
              maxlength="30"
              autocomplete="username"
              :pattern="mode === 'register' ? '^[a-zA-Z0-9_]+$' : undefined"
              title="用户名只能包含字母、数字和下划线（3~30位）"
              placeholder="例如 player01"
              class="input-field px-3.5 py-2.5"
            />
          </div>

          <Transition name="swap">
            <div v-if="mode === 'register'">
              <label class="block text-xs font-semibold text-slate-300 mb-1.5">牌桌昵称</label>
              <input
                v-model="nickname"
                type="text"
                required
                maxlength="30"
                placeholder="在牌桌上展示的名字（1~30 位）"
                class="input-field px-3.5 py-2.5"
              />
            </div>
          </Transition>

          <div>
            <div class="flex items-center justify-between mb-1.5">
              <label class="block text-xs font-semibold text-slate-300">
                {{ mode === 'register' ? '设置密码（8~64 位，含字母和数字）' : '登录密码' }}
              </label>
              <span v-if="mode === 'register'" class="text-[11px] font-bold" :class="passwordStrength.textClass">
                强度：{{ passwordStrength.label }}
              </span>
            </div>
            <div class="relative">
              <input
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                required
                :minlength="mode === 'register' ? 8 : 1"
                maxlength="64"
                :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
                :placeholder="mode === 'register' ? '至少 8 位，需同时含字母与数字' : '请输入密码'"
                class="input-field pl-3.5 pr-11 py-2.5"
              />
              <button
                type="button"
                class="absolute right-2.5 top-1/2 -translate-y-1/2 px-1.5 py-1 text-xs text-slate-400 hover:text-amber-200 transition-colors"
                :title="showPassword ? '隐藏密码' : '显示密码'"
                @click="showPassword = !showPassword"
              >
                {{ showPassword ? '🙈' : '👁️' }}
              </button>
            </div>

            <!-- Real-time password strength bar & checklist (register mode) -->
            <div v-if="mode === 'register'" class="mt-2.5 space-y-2">
              <div class="grid grid-cols-4 gap-1.5">
                <span
                  v-for="seg in 4"
                  :key="seg"
                  class="h-1.5 rounded-full transition-all duration-300"
                  :class="seg <= passwordStrength.score ? passwordStrength.barClass : 'bg-slate-800'"
                />
              </div>
              <div class="grid grid-cols-2 gap-x-2 gap-y-1 text-[11px] bg-black/30 border border-white/5 rounded-xl px-3 py-2">
                <span :class="pwdChecks.lengthOk ? 'text-emerald-300' : 'text-slate-400'">
                  {{ pwdChecks.lengthOk ? '✓' : '○' }} 长度 8~64 位
                </span>
                <span :class="pwdChecks.hasLetter && pwdChecks.hasDigit ? 'text-emerald-300' : 'text-slate-400'">
                  {{ pwdChecks.hasLetter && pwdChecks.hasDigit ? '✓' : '○' }} 含字母 + 数字
                </span>
                <span :class="pwdChecks.noSpaceOrCtrl ? 'text-emerald-300' : 'text-slate-400'">
                  {{ pwdChecks.noSpaceOrCtrl ? '✓' : '○' }} 无空格/控制字符
                </span>
                <span :class="pwdChecks.notSameAsUser ? 'text-emerald-300' : 'text-slate-400'">
                  {{ pwdChecks.notSameAsUser ? '✓' : '○' }} 不与用户名相同
                </span>
              </div>
            </div>
          </div>

          <Transition name="swap">
            <div v-if="mode === 'register'">
              <div class="flex items-center justify-between mb-1.5">
                <label class="block text-xs font-semibold text-slate-300">确认密码</label>
                <span
                  v-if="confirmPassword.length > 0"
                  class="text-[11px] font-semibold"
                  :class="confirmMatches ? 'text-emerald-300' : 'text-rose-300'"
                >
                  {{ confirmMatches ? '✓ 两次输入一致' : '两次密码不一致' }}
                </span>
              </div>
              <div class="relative">
                <input
                  v-model="confirmPassword"
                  :type="showConfirmPassword ? 'text' : 'password'"
                  required
                  minlength="8"
                  maxlength="64"
                  autocomplete="new-password"
                  placeholder="请再次输入密码"
                  class="input-field pl-3.5 pr-11 py-2.5"
                />
                <button
                  type="button"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 px-1.5 py-1 text-xs text-slate-400 hover:text-amber-200 transition-colors"
                  :title="showConfirmPassword ? '隐藏密码' : '显示密码'"
                  @click="showConfirmPassword = !showConfirmPassword"
                >
                  {{ showConfirmPassword ? '🙈' : '👁️' }}
                </button>
              </div>
            </div>
          </Transition>

          <!-- CAPTCHA verification -->
          <CaptchaField
            ref="captchaRef"
            v-model="captchaCode"
            :fetch-fn="authCaptchaFetcher"
            :disabled="loading || guestLoading"
            input-id="auth-captcha-code"
            @update:captcha-id="(id) => (captchaId = id)"
            @enabled-change="(en) => (captchaEnabled = en)"
          />

          <div
            v-if="errorMsg"
            :key="errorKey"
            class="text-xs rounded-xl px-3.5 py-2.5 animate-shake border flex items-start gap-2"
            :class="
              isRateLimited
                ? 'text-amber-200 bg-amber-950/60 border-amber-500/60'
                : 'text-rose-200 bg-rose-950/60 border-rose-600/60'
            "
          >
            <span class="shrink-0">{{ isRateLimited ? '⏳' : '⚠️' }}</span>
            <span>{{ errorMsg }}</span>
          </div>

          <button
            type="submit"
            :disabled="loading || guestLoading"
            class="btn w-full py-3 rounded-xl font-black text-sm disabled:opacity-60"
            :class="mode === 'register' ? 'btn-gold' : 'btn-emerald'"
          >
            <span v-if="loading" class="inline-flex items-center gap-2">
              <span class="w-4 h-4 rounded-full border-2 border-current border-t-transparent animate-spin" />
              提交中...
            </span>
            <span v-else>{{ mode === 'register' ? '立即注册（赠送 10,000 筹码）' : '进入牌桌大厅' }}</span>
          </button>
        </form>

        <!-- One-Click Guest Trial -->
        <div class="mt-4 pt-4 border-t border-white/10 space-y-2">
          <button
            type="button"
            :disabled="loading || guestLoading"
            class="btn btn-ghost w-full py-2.5 rounded-xl font-extrabold text-xs sm:text-sm border border-cyan-400/45 bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-200 disabled:opacity-60 flex items-center justify-center gap-2"
            @click="openGuestModal"
          >
            <span>⚡</span>
            <span>游客 AI 试玩（免注册体验 AI 练习桌，不带入正式资产）</span>
          </button>
        </div>

        <!-- Bottom subtle feature footer -->
        <div class="mt-6 pt-4 border-t border-white/5 flex items-center justify-center gap-4 text-[10px] text-slate-400">
          <span class="flex items-center gap-1"><span class="text-emerald-400">●</span> 图形验证码防护</span>
          <span class="flex items-center gap-1"><span class="text-amber-400">●</span> 支持 AI 荷官单人局</span>
          <span class="flex items-center gap-1"><span class="text-sky-400">●</span> 爆仓保护机制</span>
        </div>
      </div>
    </div>

    <!-- Guest Trial CAPTCHA Modal -->
    <Transition name="modal">
      <div
        v-if="showGuestModal"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="!guestLoading && (showGuestModal = false)"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-sm w-full p-6 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 class="text-lg font-display font-black text-gold-gradient">⚡ 游客 AI 试玩验证</h3>
              <p class="text-xs text-slate-400 mt-0.5">
                进入专属 AI 练习沙盒（5,000 试玩筹码，仅限人机练手；升级正式号将重置发放 10,000 正式筹码）
              </p>
            </div>
            <button
              type="button"
              :disabled="guestLoading"
              class="w-8 h-8 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              @click="showGuestModal = false"
            >
              ✕
            </button>
          </div>

          <form class="space-y-4" @submit.prevent="handleGuestPlay">
            <CaptchaField
              ref="guestCaptchaRef"
              v-model="guestCaptchaCode"
              :fetch-fn="fetchGuestCaptcha"
              :disabled="guestLoading"
              autofocus
              input-id="guest-captcha-code"
              @update:captcha-id="(id) => (guestCaptchaId = id)"
              @enabled-change="(en) => (guestCaptchaEnabled = en)"
            />

            <div
              v-if="guestModalError"
              class="text-xs text-rose-200 bg-rose-950/60 border border-rose-500/60 rounded-xl px-3.5 py-2 animate-shake"
            >
              ⚠️ {{ guestModalError }}
            </div>

            <div class="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                :disabled="guestLoading"
                class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold"
                @click="showGuestModal = false"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="guestLoading"
                class="btn btn-gold px-5 py-2 rounded-xl text-xs font-black disabled:opacity-60"
              >
                <span v-if="guestLoading" class="inline-flex items-center gap-1.5">
                  <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                  生成游客身份中...
                </span>
                <span v-else>验证并立即试玩 →</span>
              </button>
            </div>
          </form>
        </div>
      </div>
    </Transition>
  </div>
</template>
