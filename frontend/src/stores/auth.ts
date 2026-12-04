import axios from 'axios'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  TOKEN_STORAGE_KEY,
  claimReliefApi,
  clearAllRoomTokens,
  fetchMeApi,
  fetchReliefStatusApi,
  guestLoginApi,
  loginApi,
  logoutApi,
  registerApi,
  upgradeGuestApi,
} from '../api/client'
import type { ReliefStatus, UserProfile } from '../types/game'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(localStorage.getItem(TOKEN_STORAGE_KEY))
  const user = ref<UserProfile | null>(null)
  const initialized = ref(false)
  const reliefStatus = ref<ReliefStatus | null>(null)
  const claimingRelief = ref(false)
  const sessionNotice = ref<string | null>(null)

  const isAuthenticated = computed(() => Boolean(token.value))
  const isGuest = computed(() =>
    Boolean(user.value?.is_guest || user.value?.username?.toLowerCase().startsWith('guest_'))
  )

  function setSessionNotice(msg: string | null) {
    sessionNotice.value = msg
  }

  function consumeSessionNotice(): string | null {
    const msg = sessionNotice.value
    sessionNotice.value = null
    return msg
  }

  function resolveInvalidSessionError(err: unknown): { invalid: boolean; reason: string | null } {
    if (!axios.isAxiosError(err)) return { invalid: false, reason: null }
    const status = err.response?.status
    const detail = typeof err.response?.data?.detail === 'string' ? err.response.data.detail : ''
    if (status === 401) {
      return { invalid: true, reason: null }
    }
    if (status === 403 && detail.includes('账号已被封禁')) {
      return { invalid: true, reason: detail }
    }
    return { invalid: false, reason: null }
  }

  function setSession(newToken: string, profile: UserProfile) {
    clearAllRoomTokens()
    token.value = newToken
    user.value = profile
    reliefStatus.value = null
    sessionNotice.value = null
    localStorage.setItem(TOKEN_STORAGE_KEY, newToken)
  }

  function clearLocalSession() {
    token.value = null
    user.value = null
    reliefStatus.value = null
    localStorage.removeItem(TOKEN_STORAGE_KEY)
    clearAllRoomTokens()
  }

  async function logout(options: { notifyServer?: boolean } = {}) {
    const shouldNotify = options.notifyServer ?? true
    const hasToken = Boolean(token.value)
    if (shouldNotify && hasToken) {
      try {
        await logoutApi()
      } catch {
        // Ignore unavailable/expired logout responses so local credentials are always cleared
      }
    }
    clearLocalSession()
  }

  async function init() {
    if (initialized.value) return
    initialized.value = true
    if (!token.value) return
    try {
      user.value = await fetchMeApi()
    } catch (err) {
      const check = resolveInvalidSessionError(err)
      if (check.invalid) {
        clearLocalSession()
        if (check.reason) setSessionNotice(check.reason)
      }
    }
  }

  async function refreshMe() {
    if (!token.value) return
    try {
      user.value = await fetchMeApi()
    } catch (err) {
      const check = resolveInvalidSessionError(err)
      if (check.invalid) {
        clearLocalSession()
        if (check.reason) setSessionNotice(check.reason)
      }
      throw err
    }
  }

  async function register(
    username: string,
    nickname: string,
    password: string,
    captcha?: { captchaId: string; captchaCode: string }
  ) {
    const res = await registerApi({
      username,
      nickname,
      password,
      captcha_id: captcha?.captchaId,
      captcha_code: captcha?.captchaCode,
    })
    setSession(res.access_token, res.user)
    return res
  }

  async function login(
    username: string,
    password: string,
    captcha?: { captchaId: string; captchaCode: string }
  ) {
    const res = await loginApi({
      username,
      password,
      captcha_id: captcha?.captchaId,
      captcha_code: captcha?.captchaCode,
    })
    setSession(res.access_token, res.user)
    return res
  }

  async function guestLogin(captcha?: { captchaId: string; captchaCode: string }) {
    const res = await guestLoginApi(
      captcha
        ? { captcha_id: captcha.captchaId, captcha_code: captcha.captchaCode }
        : undefined
    )
    setSession(res.access_token, res.user)
    return res
  }

  async function upgradeGuest(
    username: string,
    nickname: string,
    password: string,
    captcha?: { captchaId: string; captchaCode: string }
  ) {
    const res = await upgradeGuestApi({
      username,
      nickname,
      password,
      captcha_id: captcha?.captchaId,
      captcha_code: captcha?.captchaCode,
    })
    token.value = res.access_token
    user.value = res.user
    localStorage.setItem(TOKEN_STORAGE_KEY, res.access_token)
    return res
  }

  function syncChips(newChips: number) {
    if (user.value) {
      user.value.chips = newChips
    }
    if (reliefStatus.value) {
      reliefStatus.value = {
        ...reliefStatus.value,
        chips: newChips,
        eligible:
          reliefStatus.value.enabled &&
          !reliefStatus.value.in_active_round &&
          newChips < reliefStatus.value.threshold &&
          reliefStatus.value.remaining_today > 0,
      }
    }
  }

  async function refreshReliefStatus() {
    if (!token.value) return null
    try {
      const status = await fetchReliefStatusApi()
      reliefStatus.value = status
      if (user.value) {
        user.value.chips = status.chips
      }
      return status
    } catch {
      return null
    }
  }

  async function claimRelief() {
    if (claimingRelief.value) return null
    claimingRelief.value = true
    try {
      const res = await claimReliefApi()
      if (user.value) {
        user.value.chips = res.chips
      }
      await refreshReliefStatus()
      return res
    } finally {
      claimingRelief.value = false
    }
  }

  return {
    token,
    user,
    initialized,
    reliefStatus,
    claimingRelief,
    sessionNotice,
    isAuthenticated,
    isGuest,
    setSessionNotice,
    consumeSessionNotice,
    init,
    refreshMe,
    refreshReliefStatus,
    claimRelief,
    register,
    login,
    guestLogin,
    upgradeGuest,
    logout,
    syncChips,
  }
})
