<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ADMIN_API_BASE_URL } from '../api/adminClient'
import { useAdminToast } from '../composables/useAdminToast'
import { useAdminAuthStore } from '../stores/adminAuth'
import { extractApiError } from '../utils/format'

const route = useRoute()
const router = useRouter()
const auth = useAdminAuthStore()
const toast = useAdminToast()

const mobileNavOpen = ref(false)
const pwdModalOpen = ref(false)
const currentPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const pwdLoading = ref(false)
const pwdError = ref('')

const navItems = [
  { name: 'admin-dashboard', path: '/', label: '监控总览', icon: '📊', desc: '实时在线与核心指标' },
  { name: 'admin-users', path: '/users', label: '用户与筹码', icon: '👥', desc: '封禁解封与筹码调账' },
  { name: 'admin-rooms', path: '/rooms', label: '房间与牌桌', icon: '🃏', desc: '房间配置与牌桌管控' },
  { name: 'admin-rounds', path: '/rounds', label: '对局记录', icon: '🏆', desc: '全局对局与手牌明细' },
  { name: 'admin-chip-logs', path: '/chip-logs', label: '筹码流水', icon: '🪙', desc: '全站账本变动检索' },
  { name: 'admin-audit-logs', path: '/audit-logs', label: '审计日志', icon: '🛡️', desc: '管理员敏感操作留痕' },
]

const currentTitle = computed(() => (typeof route.meta.title === 'string' ? route.meta.title : '后台管理'))

function openPasswordModal() {
  currentPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
  pwdError.value = ''
  pwdModalOpen.value = true
}

async function handleChangePassword() {
  pwdError.value = ''
  if (!currentPassword.value || !newPassword.value) {
    pwdError.value = '请填写当前密码和新密码'
    return
  }
  if (newPassword.value.length < 8 || !/[A-Za-z]/.test(newPassword.value) || !/[0-9]/.test(newPassword.value)) {
    pwdError.value = '新密码至少 8 位，且必须同时包含字母和数字'
    return
  }
  if (newPassword.value === currentPassword.value) {
    pwdError.value = '新密码不能与当前密码相同'
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    pwdError.value = '两次输入的新密码不一致'
    return
  }

  pwdLoading.value = true
  try {
    await auth.changePassword(currentPassword.value, newPassword.value)
    pwdModalOpen.value = false
    toast.success('密码修改成功，请使用新密码重新登录')
    await router.push({ name: 'admin-login' })
  } catch (err) {
    pwdError.value = extractApiError(err, '修改密码失败')
  } finally {
    pwdLoading.value = false
  }
}

async function handleLogout() {
  await auth.logout({ notifyServer: true })
  toast.info('已退出管理后台')
  await router.push({ name: 'admin-login' })
}
</script>

<template>
  <div class="flex min-h-screen bg-slate-950 text-slate-100">
    <!-- Mobile backdrop -->
    <div
      v-if="mobileNavOpen"
      class="fixed inset-0 z-30 bg-black/70 backdrop-blur-sm lg:hidden"
      @click="mobileNavOpen = false"
    />

    <!-- Sidebar -->
    <aside
      class="fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-slate-800 bg-slate-900/95 transition-transform duration-200 lg:static lg:translate-x-0"
      :class="mobileNavOpen ? 'translate-x-0' : '-translate-x-full'"
    >
      <div class="flex h-16 items-center gap-3 border-b border-slate-800 px-5">
        <div
          class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-amber-400 to-amber-600 font-serif text-lg font-black text-slate-950 shadow-md shadow-amber-500/20"
        >
          ♠
        </div>
        <div class="min-w-0">
          <div class="truncate text-sm font-bold tracking-wide text-slate-100">加勒比扑克后台</div>
          <div class="text-[10px] font-semibold uppercase tracking-[0.2em] text-amber-400/90">
            Admin Console · 8002
          </div>
        </div>
      </div>

      <nav class="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <router-link
          v-for="item in navItems"
          :key="item.name"
          :to="item.path"
          class="group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition"
          :class="
            route.name === item.name
              ? 'border border-amber-500/35 bg-amber-500/15 font-semibold text-amber-300 shadow-sm'
              : 'border border-transparent text-slate-300 hover:bg-slate-800/80 hover:text-white'
          "
          @click="mobileNavOpen = false"
        >
          <span class="text-base leading-none">{{ item.icon }}</span>
          <div class="min-w-0">
            <div class="truncate">{{ item.label }}</div>
            <div
              class="truncate text-[11px]"
              :class="route.name === item.name ? 'text-amber-200/70' : 'text-slate-500 group-hover:text-slate-400'"
            >
              {{ item.desc }}
            </div>
          </div>
        </router-link>
      </nav>

      <div class="border-t border-slate-800 p-4 text-xs text-slate-500">
        <div class="flex items-center justify-between">
          <span>端口隔离模式</span>
          <span class="inline-flex items-center gap-1 text-emerald-400">
            <span class="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            运行中
          </span>
        </div>
        <p class="mt-1 text-[11px] text-slate-500">API 前缀：{{ ADMIN_API_BASE_URL }}</p>
      </div>
    </aside>

    <!-- Main shell -->
    <div class="flex min-w-0 flex-1 flex-col">
      <!-- Topbar -->
      <header
        class="sticky top-0 z-20 flex h-16 items-center justify-between gap-4 border-b border-slate-800 bg-slate-950/90 px-4 backdrop-blur lg:px-6"
      >
        <div class="flex items-center gap-3">
          <button
            type="button"
            class="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-sm text-slate-300 hover:bg-slate-800 lg:hidden"
            @click="mobileNavOpen = true"
          >
            ☰
          </button>
          <div>
            <h1 class="text-base font-bold text-slate-100">{{ currentTitle }}</h1>
          </div>
        </div>

        <div class="flex items-center gap-2 sm:gap-3">
          <div
            v-if="auth.admin"
            class="hidden items-center gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 sm:flex"
          >
            <span class="inline-flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/20 text-xs font-bold text-amber-300">
              {{ (auth.admin.display_name || auth.admin.username).slice(0, 1).toUpperCase() }}
            </span>
            <div class="text-xs leading-tight">
              <div class="font-semibold text-slate-100">
                {{ auth.admin.display_name || auth.admin.username }}
              </div>
              <div class="text-[10px] text-slate-400">
                @{{ auth.admin.username }} · {{ auth.admin.role }}
              </div>
            </div>
          </div>

          <button
            type="button"
            class="admin-btn-secondary !px-3 !py-1.5 !text-xs"
            @click="openPasswordModal"
          >
            修改密码
          </button>
          <button
            type="button"
            class="admin-btn-secondary !border-rose-500/35 !px-3 !py-1.5 !text-xs !text-rose-300 hover:!bg-rose-950/50"
            @click="handleLogout"
          >
            退出登录
          </button>
        </div>
      </header>

      <!-- Route content -->
      <main class="flex-1 p-4 lg:p-6">
        <div class="mx-auto max-w-[1440px]">
          <router-view />
        </div>
      </main>
    </div>

    <!-- Change Password Modal -->
    <Teleport to="body">
      <div
        v-if="pwdModalOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        @click.self="!pwdLoading && (pwdModalOpen = false)"
      >
        <div class="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
          <div class="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h3 class="text-base font-bold text-slate-100">修改管理员密码</h3>
              <p class="mt-0.5 text-xs text-slate-400">修改成功后当前会话会失效，需重新登录</p>
            </div>
            <button
              type="button"
              class="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              :disabled="pwdLoading"
              @click="pwdModalOpen = false"
            >
              ✕
            </button>
          </div>

          <form class="space-y-4 px-5 py-4" @submit.prevent="handleChangePassword">
            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">当前密码</label>
              <input
                v-model="currentPassword"
                type="password"
                autocomplete="current-password"
                class="admin-input w-full"
                placeholder="请输入当前密码"
                :disabled="pwdLoading"
              />
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">新密码</label>
              <input
                v-model="newPassword"
                type="password"
                autocomplete="new-password"
                class="admin-input w-full"
                placeholder="至少 8 位，同时包含字母和数字"
                :disabled="pwdLoading"
              />
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">确认新密码</label>
              <input
                v-model="confirmPassword"
                type="password"
                autocomplete="new-password"
                class="admin-input w-full"
                placeholder="再次输入新密码"
                :disabled="pwdLoading"
              />
            </div>

            <div
              v-if="pwdError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
            >
              {{ pwdError }}
            </div>

            <div class="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                class="admin-btn-secondary"
                :disabled="pwdLoading"
                @click="pwdModalOpen = false"
              >
                取消
              </button>
              <button type="submit" class="admin-btn-primary" :disabled="pwdLoading">
                <span
                  v-if="pwdLoading"
                  class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent"
                />
                确认修改
              </button>
            </div>
          </form>
        </div>
      </div>
    </Teleport>
  </div>
</template>
