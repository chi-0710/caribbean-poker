import axios from 'axios'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  ADMIN_TOKEN_STORAGE_KEY,
  adminChangePasswordApi,
  adminLoginApi,
  adminLogoutApi,
  fetchAdminMeApi,
} from '../api/adminClient'
import type { AdminProfile } from '../types/admin'

export const useAdminAuthStore = defineStore('adminAuth', () => {
  const token = ref<string | null>(localStorage.getItem(ADMIN_TOKEN_STORAGE_KEY))
  const admin = ref<AdminProfile | null>(null)
  const initialized = ref(false)

  const isAuthenticated = computed(() => Boolean(token.value))

  function setSession(newToken: string, profile: AdminProfile) {
    token.value = newToken
    admin.value = profile
    localStorage.setItem(ADMIN_TOKEN_STORAGE_KEY, newToken)
  }

  function clearLocalSession() {
    token.value = null
    admin.value = null
    localStorage.removeItem(ADMIN_TOKEN_STORAGE_KEY)
  }

  async function init() {
    if (initialized.value) return
    initialized.value = true
    if (!token.value) return
    try {
      admin.value = await fetchAdminMeApi()
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 401) {
        clearLocalSession()
      }
    }
  }

  async function refreshMe() {
    if (!token.value) return
    try {
      admin.value = await fetchAdminMeApi()
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 401) {
        clearLocalSession()
      }
      throw err
    }
  }

  async function login(
    username: string,
    password: string,
    captcha?: { captchaId: string; captchaCode: string }
  ) {
    const res = await adminLoginApi({
      username,
      password,
      captcha_id: captcha?.captchaId,
      captcha_code: captcha?.captchaCode,
    })
    setSession(res.access_token, res.admin)
    return res
  }

  async function logout(options: { notifyServer?: boolean } = {}) {
    const shouldNotify = options.notifyServer ?? true
    if (shouldNotify && token.value) {
      try {
        await adminLogoutApi()
      } catch {
        // Ignore expired/unavailable logout responses so local session is always cleared
      }
    }
    clearLocalSession()
  }

  async function changePassword(currentPassword: string, newPassword: string) {
    const res = await adminChangePasswordApi({
      current_password: currentPassword,
      new_password: newPassword,
    })
    // Changing password bumps admin token_version on backend; force fresh login
    clearLocalSession()
    return res
  }

  return {
    token,
    admin,
    initialized,
    isAuthenticated,
    init,
    refreshMe,
    login,
    logout,
    changePassword,
    clearLocalSession,
  }
})
