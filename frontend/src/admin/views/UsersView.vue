<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  adjustUserChipsApi,
  banUserApi,
  fetchAdminRoundsApi,
  fetchAdminUserDetailApi,
  fetchAdminUsersApi,
  resetUserPasswordApi,
  unbanUserApi,
} from '../api/adminClient'
import ConfirmActionModal from '../components/ConfirmActionModal.vue'
import PaginationBar from '../components/PaginationBar.vue'
import { useAdminToast } from '../composables/useAdminToast'
import type { AdminRoundItem, AdminUserDetail, AdminUserItem } from '../types/admin'
import {
  bizTypeBadge,
  extractApiError,
  formatDateTime,
  formatNumber,
  formatSignedNumber,
  roundStatusBadge,
} from '../utils/format'

const router = useRouter()
const toast = useAdminToast()

// Filters & pagination
const q = ref('')
const banFilter = ref<'all' | 'normal' | 'banned'>('all')
const includeBots = ref(false)
const limit = ref(20)
const offset = ref(0)

// List state
const users = ref<AdminUserItem[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')

// User Detail Drawer
const drawerOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const userDetail = ref<AdminUserDetail | null>(null)
const detailTab = ref<'chips' | 'rounds'>('chips')
const userRecentRounds = ref<AdminRoundItem[]>([])
const roundsLoading = ref(false)

// Ban / Unban modal
const banTarget = ref<AdminUserItem | null>(null)
const banLoading = ref(false)
const banError = ref('')

const unbanTarget = ref<AdminUserItem | null>(null)
const unbanLoading = ref(false)
const unbanError = ref('')

// Reset Password modal
const resetTarget = ref<AdminUserItem | null>(null)
const resetNewPassword = ref('')
const resetConfirmPassword = ref('')
const resetDoubleConfirm = ref(false)
const resetLoading = ref(false)
const resetError = ref('')

// Adjust Chips modal
const adjustTarget = ref<AdminUserItem | null>(null)
const adjustDeltaRaw = ref<string>('')
const adjustReason = ref('')
const adjustDoubleConfirm = ref(false)
const adjustLoading = ref(false)
const adjustError = ref('')

const parsedAdjustDelta = computed(() => {
  const n = Number(adjustDeltaRaw.value)
  return Number.isInteger(n) ? n : NaN
})

const adjustPreviewAfter = computed(() => {
  if (!adjustTarget.value || Number.isNaN(parsedAdjustDelta.value)) return null
  return adjustTarget.value.chips + parsedAdjustDelta.value
})

async function loadUsers() {
  loading.value = true
  listError.value = ''
  try {
    const isBannedParam =
      banFilter.value === 'banned' ? true : banFilter.value === 'normal' ? false : undefined
    const res = await fetchAdminUsersApi({
      q: q.value.trim() || undefined,
      is_banned: isBannedParam,
      include_bots: includeBots.value,
      limit: limit.value,
      offset: offset.value,
    })
    users.value = res.items
    total.value = res.total
  } catch (err) {
    listError.value = extractApiError(err, '加载用户列表失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  offset.value = 0
  void loadUsers()
}

function handleResetFilters() {
  q.value = ''
  banFilter.value = 'all'
  includeBots.value = false
  offset.value = 0
  void loadUsers()
}

async function openUserDetail(user: AdminUserItem) {
  drawerOpen.value = true
  detailTab.value = 'chips'
  detailLoading.value = true
  detailError.value = ''
  userDetail.value = null
  userRecentRounds.value = []
  try {
    const [detail, roundsRes] = await Promise.all([
      fetchAdminUserDetailApi(user.id),
      fetchAdminRoundsApi({ user_id: user.id, limit: 10, offset: 0 }).catch(() => null),
    ])
    userDetail.value = detail
    if (roundsRes) {
      userRecentRounds.value = roundsRes.items
    }
  } catch (err) {
    detailError.value = extractApiError(err, '加载用户详情失败')
  } finally {
    detailLoading.value = false
    roundsLoading.value = false
  }
}

async function refreshDetailIfOpen(userId: number) {
  if (drawerOpen.value && userDetail.value?.id === userId) {
    try {
      userDetail.value = await fetchAdminUserDetailApi(userId)
    } catch {
      // Ignore silent refresh error
    }
  }
}

// --- Ban ---
function openBanModal(user: AdminUserItem) {
  banTarget.value = user
  banError.value = ''
}

async function submitBan(payload: { reason: string }) {
  if (!banTarget.value) return
  banLoading.value = true
  banError.value = ''
  try {
    const res = await banUserApi(banTarget.value.id, { reason: payload.reason })
    const actionHint =
      res.table_action === 'removed_immediately'
        ? '已立即移出座位'
        : res.table_action === 'leave_after_round'
          ? '对局进行中，已标记本局结束自动离桌'
          : '未在牌桌入座'
    toast.success(
      `已封禁 ${res.user.username}（断开 ${res.disconnected_connections} 个连接，${actionHint}）`
    )
    const uid = banTarget.value.id
    banTarget.value = null
    await Promise.all([loadUsers(), refreshDetailIfOpen(uid)])
  } catch (err) {
    banError.value = extractApiError(err, '封禁用户失败')
  } finally {
    banLoading.value = false
  }
}

// --- Unban ---
function openUnbanModal(user: AdminUserItem) {
  unbanTarget.value = user
  unbanError.value = ''
}

async function submitUnban(payload: { reason: string }) {
  if (!unbanTarget.value) return
  unbanLoading.value = true
  unbanError.value = ''
  try {
    const res = await unbanUserApi(unbanTarget.value.id, {
      reason: payload.reason || undefined,
    })
    toast.success(`已解封用户 ${res.username}`)
    const uid = unbanTarget.value.id
    unbanTarget.value = null
    await Promise.all([loadUsers(), refreshDetailIfOpen(uid)])
  } catch (err) {
    unbanError.value = extractApiError(err, '解封用户失败')
  } finally {
    unbanLoading.value = false
  }
}

// --- Reset Password ---
function openResetModal(user: AdminUserItem) {
  resetTarget.value = user
  resetNewPassword.value = ''
  resetConfirmPassword.value = ''
  resetDoubleConfirm.value = false
  resetError.value = ''
}

async function submitResetPassword() {
  if (!resetTarget.value) return
  resetError.value = ''
  const pwd = resetNewPassword.value
  if (pwd.length < 8 || !/[A-Za-z]/.test(pwd) || !/[0-9]/.test(pwd)) {
    resetError.value = '新密码至少 8 位，且必须同时包含字母和数字'
    return
  }
  if (pwd !== resetConfirmPassword.value) {
    resetError.value = '两次输入的新密码不一致'
    return
  }
  if (!resetDoubleConfirm.value) {
    resetError.value = '请先勾选二次确认选项'
    return
  }

  resetLoading.value = true
  try {
    await resetUserPasswordApi(resetTarget.value.id, { new_password: pwd })
    toast.success(`已重置 ${resetTarget.value.username} 的密码，其旧登录会话已失效`)
    const uid = resetTarget.value.id
    resetTarget.value = null
    await Promise.all([loadUsers(), refreshDetailIfOpen(uid)])
  } catch (err) {
    resetError.value = extractApiError(err, '重置密码失败')
  } finally {
    resetLoading.value = false
  }
}

// --- Adjust Chips ---
function openAdjustModal(user: AdminUserItem) {
  adjustTarget.value = user
  adjustDeltaRaw.value = ''
  adjustReason.value = ''
  adjustDoubleConfirm.value = false
  adjustError.value = ''
}

function applyQuickDelta(val: number) {
  adjustDeltaRaw.value = String(val)
}

async function submitAdjustChips() {
  if (!adjustTarget.value) return
  adjustError.value = ''
  const delta = parsedAdjustDelta.value
  if (Number.isNaN(delta) || delta === 0) {
    adjustError.value = '请输入非零整数调账金额（正数发放，负数扣减）'
    return
  }
  if (adjustPreviewAfter.value !== null && adjustPreviewAfter.value < 0) {
    adjustError.value = '调账后余额不能为负数'
    return
  }
  const reason = adjustReason.value.trim()
  if (!reason) {
    adjustError.value = '请填写调账原因'
    return
  }
  if (!adjustDoubleConfirm.value) {
    adjustError.value = '请先勾选二次确认选项'
    return
  }

  adjustLoading.value = true
  try {
    const res = await adjustUserChipsApi(adjustTarget.value.id, { delta, reason })
    const extra = res.dealer_auto_stood_down ? '（庄家余额不足，已自动下庄）' : ''
    toast.success(
      `调账成功：${res.username} ${formatSignedNumber(res.delta)}，最新余额 ${formatNumber(res.chips_after)}${extra}`
    )
    const uid = adjustTarget.value.id
    adjustTarget.value = null
    await Promise.all([loadUsers(), refreshDetailIfOpen(uid)])
  } catch (err) {
    adjustError.value = extractApiError(err, '筹码调账失败')
  } finally {
    adjustLoading.value = false
  }
}

function jumpToUserChipLogs(userId: number) {
  void router.push({ name: 'admin-chip-logs', query: { user_id: String(userId) } })
}

function jumpToUserRounds(userId: number) {
  void router.push({ name: 'admin-rounds', query: { user_id: String(userId) } })
}

function jumpToRoomTable(roomId: number) {
  void router.push({ name: 'admin-rooms', query: { table: String(roomId) } })
}

onMounted(() => {
  void loadUsers()
})
</script>

<template>
  <div class="space-y-5">
    <!-- Filter bar -->
    <div class="admin-card p-4">
      <form class="flex flex-wrap items-end gap-3" @submit.prevent="handleSearch">
        <div class="min-w-[220px] flex-1">
          <label class="mb-1 block text-xs font-semibold text-slate-400">搜索玩家</label>
          <input
            v-model="q"
            type="text"
            class="admin-input w-full"
            placeholder="用户名或昵称关键字..."
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">账号状态</label>
          <select v-model="banFilter" class="admin-select" @change="handleSearch">
            <option value="all">全部状态</option>
            <option value="normal">仅正常用户</option>
            <option value="banned">仅封禁用户</option>
          </select>
        </div>

        <label
          class="flex h-[38px] cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-3 text-xs text-slate-300"
        >
          <input
            v-model="includeBots"
            type="checkbox"
            class="h-4 w-4 rounded border-slate-600 bg-slate-900 accent-amber-500"
            @change="handleSearch"
          />
          <span>包含 Bot 账号</span>
        </label>

        <div class="flex items-center gap-2">
          <button type="submit" class="admin-btn-primary">查询</button>
          <button type="button" class="admin-btn-secondary" @click="handleResetFilters">重置</button>
        </div>
      </form>
    </div>

    <div
      v-if="listError"
      class="rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
    >
      {{ listError }}
    </div>

    <!-- Users table -->
    <div class="admin-card overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full min-w-[960px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-4 py-3 font-semibold">ID</th>
              <th class="px-4 py-3 font-semibold">账号 / 昵称</th>
              <th class="px-4 py-3 font-semibold">当前筹码</th>
              <th class="px-4 py-3 font-semibold">在线与座位</th>
              <th class="px-4 py-3 font-semibold">状态</th>
              <th class="px-4 py-3 font-semibold">注册时间</th>
              <th class="px-4 py-3 text-right font-semibold">管理操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && users.length === 0">
              <td colspan="7" class="px-4 py-10 text-center text-slate-400">正在加载用户列表...</td>
            </tr>
            <tr v-else-if="users.length === 0">
              <td colspan="7" class="px-4 py-10 text-center text-slate-500">没有符合条件的用户</td>
            </tr>
            <tr
              v-for="u in users"
              :key="u.id"
              class="transition hover:bg-slate-800/40"
            >
              <td class="px-4 py-3 font-mono text-xs text-slate-400">#{{ u.id }}</td>
              <td class="px-4 py-3">
                <div class="flex items-center gap-2">
                  <span
                    class="h-2 w-2 shrink-0 rounded-full"
                    :class="u.is_online ? 'bg-emerald-400' : 'bg-slate-600'"
                    :title="u.is_online ? '在线' : '离线'"
                  />
                  <div>
                    <div class="flex items-center gap-1.5 font-medium text-slate-100">
                      <span>{{ u.nickname }}</span>
                      <span
                        v-if="u.is_bot"
                        class="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
                      >
                        BOT
                      </span>
                    </div>
                    <div class="font-mono text-xs text-slate-400">@{{ u.username }}</div>
                  </div>
                </div>
              </td>
              <td class="px-4 py-3 font-mono font-semibold text-amber-300">
                {{ formatNumber(u.chips) }}
              </td>
              <td class="px-4 py-3 text-xs">
                <div class="flex items-center gap-2">
                  <span :class="u.is_online ? 'text-emerald-400' : 'text-slate-500'">
                    {{ u.is_online ? '在线' : '离线' }}
                  </span>
                  <button
                    v-if="u.seated_room_id"
                    type="button"
                    class="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[11px] text-amber-300 hover:bg-amber-500/20"
                    @click="jumpToRoomTable(u.seated_room_id)"
                  >
                    房 #{{ u.seated_room_id }}
                  </button>
                </div>
              </td>
              <td class="px-4 py-3 text-xs">
                <span
                  v-if="u.is_banned"
                  class="inline-flex items-center rounded-md border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-medium text-rose-300"
                  :title="u.banned_reason || ''"
                >
                  已封禁
                </span>
                <span
                  v-else
                  class="inline-flex items-center rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 font-medium text-emerald-300"
                >
                  正常
                </span>
                <div v-if="u.is_banned && u.banned_reason" class="mt-1 max-w-[180px] truncate text-[11px] text-rose-300/80">
                  {{ u.banned_reason }}
                </div>
              </td>
              <td class="px-4 py-3 font-mono text-xs text-slate-400">
                {{ formatDateTime(u.created_at) }}
              </td>
              <td class="px-4 py-3 text-right">
                <div class="inline-flex flex-wrap items-center justify-end gap-1.5">
                  <button
                    type="button"
                    class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                    @click="openUserDetail(u)"
                  >
                    详情
                  </button>
                  <button
                    type="button"
                    class="admin-btn-secondary !border-amber-500/35 !px-2.5 !py-1 !text-xs !text-amber-300 hover:!bg-amber-500/10"
                    @click="openAdjustModal(u)"
                  >
                    调账
                  </button>
                  <button
                    v-if="!u.is_banned"
                    type="button"
                    class="admin-btn-secondary !border-rose-500/35 !px-2.5 !py-1 !text-xs !text-rose-300 hover:!bg-rose-950/60"
                    :disabled="u.is_bot"
                    :title="u.is_bot ? 'Bot 账号不可封禁' : '封禁该账号'"
                    @click="openBanModal(u)"
                  >
                    封禁
                  </button>
                  <button
                    v-else
                    type="button"
                    class="admin-btn-secondary !border-emerald-500/35 !px-2.5 !py-1 !text-xs !text-emerald-300 hover:!bg-emerald-950/50"
                    @click="openUnbanModal(u)"
                  >
                    解封
                  </button>
                  <button
                    type="button"
                    class="admin-btn-ghost"
                    :disabled="u.is_bot"
                    :title="u.is_bot ? 'Bot 账号不可重置密码' : '重置登录密码'"
                    @click="openResetModal(u)"
                  >
                    改密
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :total="total"
        :limit="limit"
        :offset="offset"
        @update:offset="(val) => { offset = val; loadUsers() }"
        @update:limit="(val) => { limit = val; offset = 0; loadUsers() }"
      />
    </div>

    <!-- User Detail Drawer -->
    <Teleport to="body">
      <div
        v-if="drawerOpen"
        class="fixed inset-0 z-40 flex justify-end bg-black/70 backdrop-blur-sm"
        @click.self="drawerOpen = false"
      >
        <div class="flex h-full w-full max-w-2xl flex-col border-l border-slate-800 bg-slate-950 shadow-2xl">
          <div class="flex items-center justify-between border-b border-slate-800 px-6 py-4">
            <div>
              <h3 class="text-base font-bold text-slate-100">
                玩家详情
                <span v-if="userDetail" class="ml-2 font-mono text-xs text-slate-400">
                  #{{ userDetail.id }} · @{{ userDetail.username }}
                </span>
              </h3>
            </div>
            <button
              type="button"
              class="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
              @click="drawerOpen = false"
            >
              ✕
            </button>
          </div>

          <div class="flex-1 overflow-y-auto p-6 space-y-5">
            <div v-if="detailLoading" class="py-12 text-center text-sm text-slate-400">
              正在加载玩家详情...
            </div>
            <div
              v-else-if="detailError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
            >
              {{ detailError }}
            </div>

            <template v-else-if="userDetail">
              <!-- Profile header -->
              <div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
                <div class="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div class="flex items-center gap-2">
                      <span class="text-lg font-bold text-slate-100">{{ userDetail.nickname }}</span>
                      <span
                        v-if="userDetail.is_bot"
                        class="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
                      >
                        BOT
                      </span>
                      <span
                        v-if="userDetail.is_banned"
                        class="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-xs font-medium text-rose-300"
                      >
                        已封禁
                      </span>
                      <span
                        v-else
                        class="rounded border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-xs font-medium text-emerald-300"
                      >
                        正常
                      </span>
                    </div>
                    <div class="mt-1 text-xs text-slate-400">
                      用户名：<span class="font-mono text-slate-300">{{ userDetail.username }}</span> ·
                      Token 版本：<span class="font-mono text-slate-300">v{{ userDetail.token_version }}</span> ·
                      注册：{{ formatDateTime(userDetail.created_at) }}
                    </div>
                    <div
                      v-if="userDetail.is_banned"
                      class="mt-2 rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
                    >
                      封禁原因：{{ userDetail.banned_reason || '未注明' }}
                      <span v-if="userDetail.banned_at" class="ml-2 text-rose-300/75">
                        （{{ formatDateTime(userDetail.banned_at) }}）
                      </span>
                    </div>
                  </div>

                  <div class="text-right">
                    <div class="text-xs text-slate-400">当前筹码余额</div>
                    <div class="font-mono text-2xl font-bold text-amber-300">
                      {{ formatNumber(userDetail.chips) }}
                    </div>
                  </div>
                </div>

                <!-- Quick actions -->
                <div class="mt-4 flex flex-wrap gap-2 border-t border-slate-800 pt-3">
                  <button
                    type="button"
                    class="admin-btn-primary !px-3 !py-1.5 !text-xs"
                    @click="openAdjustModal(userDetail)"
                  >
                    筹码调账
                  </button>
                  <button
                    v-if="!userDetail.is_banned"
                    type="button"
                    class="admin-btn-danger !px-3 !py-1.5 !text-xs"
                    :disabled="userDetail.is_bot"
                    @click="openBanModal(userDetail)"
                  >
                    封禁账号
                  </button>
                  <button
                    v-else
                    type="button"
                    class="admin-btn-secondary !border-emerald-500/40 !px-3 !py-1.5 !text-xs !text-emerald-300"
                    @click="openUnbanModal(userDetail)"
                  >
                    解封账号
                  </button>
                  <button
                    type="button"
                    class="admin-btn-secondary !px-3 !py-1.5 !text-xs"
                    :disabled="userDetail.is_bot"
                    @click="openResetModal(userDetail)"
                  >
                    重置密码
                  </button>
                  <button
                    type="button"
                    class="admin-btn-secondary !px-3 !py-1.5 !text-xs"
                    @click="jumpToUserChipLogs(userDetail.id)"
                  >
                    全部流水 ↗
                  </button>
                  <button
                    type="button"
                    class="admin-btn-secondary !px-3 !py-1.5 !text-xs"
                    @click="jumpToUserRounds(userDetail.id)"
                  >
                    全部对局 ↗
                  </button>
                </div>
              </div>

              <!-- Stats grid -->
              <div class="grid grid-cols-2 gap-3 sm:grid-cols-5">
                <div class="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div class="text-[11px] text-slate-400">总参与局数</div>
                  <div class="mt-1 font-mono text-lg font-bold text-slate-100">
                    {{ formatNumber(userDetail.stats.rounds_played) }}
                  </div>
                </div>
                <div class="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div class="text-[11px] text-slate-400">做庄局数</div>
                  <div class="mt-1 font-mono text-lg font-bold text-amber-300">
                    {{ formatNumber(userDetail.stats.rounds_as_dealer) }}
                  </div>
                </div>
                <div class="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div class="text-[11px] text-slate-400">闲家局数</div>
                  <div class="mt-1 font-mono text-lg font-bold text-sky-300">
                    {{ formatNumber(userDetail.stats.rounds_as_player) }}
                  </div>
                </div>
                <div class="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div class="text-[11px] text-slate-400">累计牌局净盈亏</div>
                  <div
                    class="mt-1 font-mono text-lg font-bold"
                    :class="
                      userDetail.stats.total_net_profit > 0
                        ? 'text-emerald-400'
                        : userDetail.stats.total_net_profit < 0
                          ? 'text-rose-400'
                          : 'text-slate-200'
                    "
                  >
                    {{ formatSignedNumber(userDetail.stats.total_net_profit) }}
                  </div>
                </div>
                <div class="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div class="text-[11px] text-slate-400">累计后台调账</div>
                  <div
                    class="mt-1 font-mono text-lg font-bold"
                    :class="
                      userDetail.stats.total_admin_adjust > 0
                        ? 'text-fuchsia-300'
                        : userDetail.stats.total_admin_adjust < 0
                          ? 'text-rose-300'
                          : 'text-slate-200'
                    "
                  >
                    {{ formatSignedNumber(userDetail.stats.total_admin_adjust) }}
                  </div>
                </div>
              </div>

              <!-- Tabs -->
              <div>
                <div class="flex gap-2 border-b border-slate-800">
                  <button
                    type="button"
                    class="border-b-2 px-3 py-2 text-xs font-semibold transition"
                    :class="
                      detailTab === 'chips'
                        ? 'border-amber-400 text-amber-300'
                        : 'border-transparent text-slate-400 hover:text-slate-200'
                    "
                    @click="detailTab = 'chips'"
                  >
                    近期筹码流水 ({{ userDetail.recent_chip_logs.length }})
                  </button>
                  <button
                    type="button"
                    class="border-b-2 px-3 py-2 text-xs font-semibold transition"
                    :class="
                      detailTab === 'rounds'
                        ? 'border-amber-400 text-amber-300'
                        : 'border-transparent text-slate-400 hover:text-slate-200'
                    "
                    @click="detailTab = 'rounds'"
                  >
                    近期参与对局 ({{ userRecentRounds.length }})
                  </button>
                </div>

                <!-- Chip Logs Tab -->
                <div v-if="detailTab === 'chips'" class="mt-3 space-y-2">
                  <div
                    v-if="userDetail.recent_chip_logs.length === 0"
                    class="py-8 text-center text-xs text-slate-500"
                  >
                    暂无近期筹码流水
                  </div>
                  <div
                    v-for="log in userDetail.recent_chip_logs"
                    :key="log.id"
                    class="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 px-3.5 py-2.5 text-xs"
                  >
                    <div class="min-w-0">
                      <div class="flex items-center gap-2">
                        <span
                          class="rounded border px-1.5 py-0.5 text-[10px] font-medium"
                          :class="bizTypeBadge(log.biz_type).cls"
                        >
                          {{ bizTypeBadge(log.biz_type).label }}
                        </span>
                        <span v-if="log.round_id" class="font-mono text-slate-400">
                          局 #{{ log.round_id }}
                        </span>
                        <span class="truncate text-slate-300">{{ log.remark || '-' }}</span>
                      </div>
                      <div class="mt-1 font-mono text-[11px] text-slate-500">
                        {{ formatDateTime(log.created_at) }}
                      </div>
                    </div>
                    <div class="shrink-0 text-right font-mono">
                      <div
                        class="text-sm font-bold"
                        :class="log.change_amount >= 0 ? 'text-emerald-400' : 'text-rose-400'"
                      >
                        {{ formatSignedNumber(log.change_amount) }}
                      </div>
                      <div class="text-[11px] text-slate-400">
                        余额 {{ formatNumber(log.balance_after) }}
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Recent Rounds Tab -->
                <div v-else class="mt-3 space-y-2">
                  <div v-if="roundsLoading" class="py-8 text-center text-xs text-slate-400">
                    加载对局中...
                  </div>
                  <div
                    v-else-if="userRecentRounds.length === 0"
                    class="py-8 text-center text-xs text-slate-500"
                  >
                    暂无近期参与对局
                  </div>
                  <div
                    v-for="r in userRecentRounds"
                    :key="r.id"
                    class="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 px-3.5 py-2.5 text-xs"
                  >
                    <div>
                      <div class="flex items-center gap-2">
                        <span class="font-mono font-semibold text-slate-200">局 #{{ r.id }}</span>
                        <span class="text-slate-300">{{ r.room_name }}</span>
                        <span
                          class="rounded border px-1.5 py-0.5 text-[10px]"
                          :class="roundStatusBadge(r.status).cls"
                        >
                          {{ roundStatusBadge(r.status).label }}
                        </span>
                        <span
                          v-if="r.dealer_user_id === userDetail.id"
                          class="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300"
                        >
                          庄家
                        </span>
                      </div>
                      <div class="mt-1 font-mono text-[11px] text-slate-500">
                        {{ formatDateTime(r.started_at) }} · 闲家 {{ r.player_count }} 人
                      </div>
                    </div>
                    <div class="text-right">
                      <div class="text-[11px] text-slate-400">庄家盈亏</div>
                      <div
                        class="font-mono font-semibold"
                        :class="
                          r.dealer_net_profit > 0
                            ? 'text-emerald-400'
                            : r.dealer_net_profit < 0
                              ? 'text-rose-400'
                              : 'text-slate-300'
                        "
                      >
                        {{ formatSignedNumber(r.dealer_net_profit) }}
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Ban Modal -->
    <ConfirmActionModal
      :open="Boolean(banTarget)"
      title="封禁玩家账号"
      :description="banTarget ? `目标账号：${banTarget.nickname} (@${banTarget.username}, ID #${banTarget.id})` : ''"
      confirm-text="确认封禁"
      :danger="true"
      :loading="banLoading"
      :error="banError"
      reason-label="封禁原因"
      reason-placeholder="请输入具体封禁原因（玩家登录时可见，并记录审计日志）"
      :reason-required="true"
      :require-double-confirm="true"
      double-confirm-label="我确认立即封禁该账号：将使其 Token 失效、强制断开 WebSocket，并在空闲时立即移出牌桌（对局中则本局结束后离桌）"
      @close="banTarget = null"
      @confirm="submitBan"
    />

    <!-- Unban Modal -->
    <ConfirmActionModal
      :open="Boolean(unbanTarget)"
      title="解封玩家账号"
      :description="unbanTarget ? `目标账号：${unbanTarget.nickname} (@${unbanTarget.username}, ID #${unbanTarget.id})` : ''"
      confirm-text="确认解封"
      :danger="false"
      :loading="unbanLoading"
      :error="unbanError"
      reason-label="解封备注"
      reason-placeholder="可选填写解封说明（将记入操作审计日志）"
      :reason-required="false"
      :require-double-confirm="true"
      double-confirm-label="确认解除该账号的封禁状态，允许其重新登录游戏"
      @close="unbanTarget = null"
      @confirm="submitUnban"
    />

    <!-- Reset Password Modal -->
    <Teleport to="body">
      <div
        v-if="resetTarget"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        @click.self="!resetLoading && (resetTarget = null)"
      >
        <div class="w-full max-w-md rounded-xl border border-amber-500/35 bg-slate-900 shadow-2xl">
          <div class="flex items-start justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h3 class="text-base font-bold text-amber-300">重置玩家登录密码</h3>
              <p class="mt-1 text-xs text-slate-400">
                目标账号：{{ resetTarget.nickname }} (@{{ resetTarget.username }})
              </p>
            </div>
            <button
              type="button"
              class="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              :disabled="resetLoading"
              @click="resetTarget = null"
            >
              ✕
            </button>
          </div>

          <form class="space-y-4 px-5 py-4" @submit.prevent="submitResetPassword">
            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">新密码 *</label>
              <input
                v-model="resetNewPassword"
                type="password"
                class="admin-input w-full"
                placeholder="至少 8 位，必须包含字母和数字"
                :disabled="resetLoading"
              />
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">确认新密码 *</label>
              <input
                v-model="resetConfirmPassword"
                type="password"
                class="admin-input w-full"
                placeholder="再次输入新密码"
                :disabled="resetLoading"
              />
            </div>

            <label
              class="flex cursor-pointer items-start gap-2.5 rounded-lg border border-amber-500/30 bg-amber-950/25 px-3 py-2.5 text-xs text-amber-200"
            >
              <input
                v-model="resetDoubleConfirm"
                type="checkbox"
                class="mt-0.5 h-4 w-4 rounded border-slate-600 bg-slate-950 accent-amber-500"
                :disabled="resetLoading"
              />
              <span>确认重置该玩家密码，并使其当前所有已签发的登录 Token 立即失效</span>
            </label>

            <div
              v-if="resetError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
            >
              {{ resetError }}
            </div>

            <div class="flex justify-end gap-2 pt-2">
              <button
                type="button"
                class="admin-btn-secondary"
                :disabled="resetLoading"
                @click="resetTarget = null"
              >
                取消
              </button>
              <button
                type="submit"
                class="admin-btn-primary"
                :disabled="resetLoading || !resetDoubleConfirm"
              >
                {{ resetLoading ? '提交中...' : '确认重置密码' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Teleport>

    <!-- Adjust Chips Modal -->
    <Teleport to="body">
      <div
        v-if="adjustTarget"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        @click.self="!adjustLoading && (adjustTarget = null)"
      >
        <div class="w-full max-w-lg rounded-xl border border-amber-500/40 bg-slate-900 shadow-2xl">
          <div class="flex items-start justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h3 class="text-base font-bold text-amber-300">筹码人工调账</h3>
              <p class="mt-1 text-xs text-slate-400">
                目标账号：{{ adjustTarget.nickname }} (@{{ adjustTarget.username }}, ID #{{ adjustTarget.id }})
              </p>
            </div>
            <button
              type="button"
              class="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              :disabled="adjustLoading"
              @click="adjustTarget = null"
            >
              ✕
            </button>
          </div>

          <form class="space-y-4 px-5 py-4" @submit.prevent="submitAdjustChips">
            <!-- Balance preview -->
            <div class="grid grid-cols-3 gap-3 rounded-lg border border-slate-800 bg-slate-950/80 p-3 text-center">
              <div>
                <div class="text-[11px] text-slate-400">调账前余额</div>
                <div class="mt-1 font-mono text-base font-bold text-slate-200">
                  {{ formatNumber(adjustTarget.chips) }}
                </div>
              </div>
              <div>
                <div class="text-[11px] text-slate-400">本次变动</div>
                <div
                  class="mt-1 font-mono text-base font-bold"
                  :class="
                    Number.isNaN(parsedAdjustDelta) || parsedAdjustDelta === 0
                      ? 'text-slate-500'
                      : parsedAdjustDelta > 0
                        ? 'text-emerald-400'
                        : 'text-rose-400'
                  "
                >
                  {{
                    Number.isNaN(parsedAdjustDelta)
                      ? '-'
                      : formatSignedNumber(parsedAdjustDelta)
                  }}
                </div>
              </div>
              <div>
                <div class="text-[11px] text-slate-400">预计调账后</div>
                <div
                  class="mt-1 font-mono text-base font-bold"
                  :class="
                    adjustPreviewAfter === null
                      ? 'text-slate-500'
                      : adjustPreviewAfter < 0
                        ? 'text-rose-400'
                        : 'text-amber-300'
                  "
                >
                  {{ adjustPreviewAfter === null ? '-' : formatNumber(adjustPreviewAfter) }}
                </div>
              </div>
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">
                调账金额（正数为发放，负数为扣减）*
              </label>
              <input
                v-model="adjustDeltaRaw"
                type="number"
                step="1"
                class="admin-input w-full font-mono"
                placeholder="例如 5000 或 -1000"
                :disabled="adjustLoading"
              />
              <div class="mt-2 flex flex-wrap gap-1.5">
                <button
                  v-for="preset in [1000, 5000, 10000, -1000, -5000]"
                  :key="preset"
                  type="button"
                  class="rounded-md border px-2 py-1 font-mono text-xs transition"
                  :class="
                    preset > 0
                      ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
                      : 'border-rose-500/30 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20'
                  "
                  @click="applyQuickDelta(preset)"
                >
                  {{ preset > 0 ? `+${preset}` : preset }}
                </button>
              </div>
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">调账原因 *</label>
              <textarea
                v-model="adjustReason"
                rows="2"
                maxlength="255"
                class="admin-input w-full resize-none"
                placeholder="请输入调账原因（写入 ADMIN_ADJUST 筹码流水与审计日志）"
                :disabled="adjustLoading"
              />
            </div>

            <label
              class="flex cursor-pointer items-start gap-2.5 rounded-lg border border-amber-500/35 bg-amber-950/25 px-3 py-2.5 text-xs text-amber-200"
            >
              <input
                v-model="adjustDoubleConfirm"
                type="checkbox"
                class="mt-0.5 h-4 w-4 rounded border-slate-600 bg-slate-950 accent-amber-500"
                :disabled="adjustLoading"
              />
              <span>我已核对用户账号与调账金额，确认执行本次筹码账本变更</span>
            </label>

            <div
              v-if="adjustError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
            >
              {{ adjustError }}
            </div>

            <div class="flex justify-end gap-2 pt-2">
              <button
                type="button"
                class="admin-btn-secondary"
                :disabled="adjustLoading"
                @click="adjustTarget = null"
              >
                取消
              </button>
              <button
                type="submit"
                class="admin-btn-primary"
                :disabled="
                  adjustLoading ||
                  !adjustDoubleConfirm ||
                  !adjustReason.trim() ||
                  Number.isNaN(parsedAdjustDelta) ||
                  parsedAdjustDelta === 0 ||
                  (adjustPreviewAfter !== null && adjustPreviewAfter < 0)
                "
              >
                {{ adjustLoading ? '提交调账中...' : '确认执行调账' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Teleport>
  </div>
</template>
