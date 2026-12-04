<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  abortTableRoundApi,
  createAdminRoomApi,
  fetchAdminRoomsApi,
  fetchAdminTableApi,
  forceCloseRoomApi,
  kickTableUserApi,
  reopenRoomApi,
  updateAdminRoomApi,
} from '../api/adminClient'
import CardBadgeList from '../components/CardBadgeList.vue'
import ConfirmActionModal from '../components/ConfirmActionModal.vue'
import PaginationBar from '../components/PaginationBar.vue'
import { useAdminToast } from '../composables/useAdminToast'
import type { AdminRoomItem, AdminTableSnapshot } from '../types/admin'
import {
  actionLabel,
  extractApiError,
  formatDateTime,
  formatNumber,
  phaseBadge,
  roomStatusBadge,
} from '../utils/format'

const route = useRoute()
const router = useRouter()
const toast = useAdminToast()

// Filters & pagination
const q = ref('')
const statusFilter = ref('')
const limit = ref(20)
const offset = ref(0)

// List state
const rooms = ref<AdminRoomItem[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')

// Create / Edit Room modal
const roomModalOpen = ref(false)
const editingRoom = ref<AdminRoomItem | null>(null)
const formName = ref('')
const formMinAnte = ref(10)
const formMaxAnte = ref(500)
const formDealerMinChips = ref(2000)
const formMaxLossPerRound = ref('')
const formBettingTimeoutSeconds = ref(20)
const formPassword = ref('')
const formClearPassword = ref(false)
const formLoading = ref(false)
const formError = ref('')

// Live Table Drawer
const tableDrawerOpen = ref(false)
const activeTableRoomId = ref<number | null>(null)
const tableSnapshot = ref<AdminTableSnapshot | null>(null)
const tableLoading = ref(false)
const tableError = ref('')
const tableAutoRefresh = ref(true)
let tablePollTimer: number | null = null

// High-risk confirmation targets
const forceCloseTarget = ref<{ id: number; name: string } | null>(null)
const forceCloseLoading = ref(false)
const forceCloseError = ref('')

const reopenTarget = ref<{ id: number; name: string } | null>(null)
const reopenLoading = ref(false)
const reopenError = ref('')

const abortRoundTarget = ref<{ id: number; name: string; phase: string } | null>(null)
const abortRoundLoading = ref(false)
const abortRoundError = ref('')

const kickTarget = ref<{
  roomId: number
  roomName: string
  userId: number
  nickname: string
  username: string
  roleLabel: string
} | null>(null)
const kickLoading = ref(false)
const kickError = ref('')

const tableSlots = computed(() => {
  const players = tableSnapshot.value?.players ?? []
  const result = []
  for (let seatNo = 1; seatNo <= 6; seatNo += 1) {
    result.push({
      seatNo,
      player: players[seatNo - 1] ?? null,
    })
  }
  return result
})

const remainingSeconds = computed(() => {
  const snap = tableSnapshot.value
  if (!snap || !snap.deadline_ts) return null
  const diff = Math.max(0, Math.ceil(snap.deadline_ts - snap.server_now_ts))
  return diff
})

async function loadRooms() {
  loading.value = true
  listError.value = ''
  try {
    const res = await fetchAdminRoomsApi({
      status: statusFilter.value || undefined,
      q: q.value.trim() || undefined,
      limit: limit.value,
      offset: offset.value,
    })
    rooms.value = res.items
    total.value = res.total
  } catch (err) {
    listError.value = extractApiError(err, '加载房间列表失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  offset.value = 0
  void loadRooms()
}

function handleResetFilters() {
  q.value = ''
  statusFilter.value = ''
  offset.value = 0
  void loadRooms()
}

// --- Create / Edit Room ---
function openCreateRoomModal() {
  editingRoom.value = null
  formName.value = ''
  formMinAnte.value = 10
  formMaxAnte.value = 500
  formDealerMinChips.value = 2000
  formMaxLossPerRound.value = ''
  formBettingTimeoutSeconds.value = 20
  formPassword.value = ''
  formClearPassword.value = false
  formError.value = ''
  roomModalOpen.value = true
}

function openEditRoomModal(room: AdminRoomItem) {
  editingRoom.value = room
  formName.value = room.name
  formMinAnte.value = room.min_ante
  formMaxAnte.value = room.max_ante
  formDealerMinChips.value = room.dealer_min_chips
  formMaxLossPerRound.value = room.max_loss_per_round != null ? String(room.max_loss_per_round) : ''
  formBettingTimeoutSeconds.value = room.betting_timeout_seconds ?? 20
  formPassword.value = ''
  formClearPassword.value = false
  formError.value = ''
  roomModalOpen.value = true
}

async function submitRoomForm() {
  formError.value = ''
  const trimmedName = formName.value.trim()
  if (trimmedName.length < 2 || trimmedName.length > 60) {
    formError.value = '房间名称长度需在 2~60 个字符之间'
    return
  }
  if (formMinAnte.value < 1 || formMaxAnte.value < formMinAnte.value) {
    formError.value = '最大底注必须大于或等于最小底注'
    return
  }
  if (formDealerMinChips.value < formMinAnte.value * 10) {
    formError.value = `庄家最低门槛至少为最小底注的 10 倍（>= ${formMinAnte.value * 10}）`
    return
  }
  const rawMaxLoss = String(formMaxLossPerRound.value ?? '').trim()
  let parsedMaxLoss: number | null = null
  if (rawMaxLoss !== '') {
    if (!/^\d+$/.test(rawMaxLoss)) {
      formError.value = '单手封顶金额必须为正整数，或留空表示不限制'
      return
    }
    parsedMaxLoss = Number(rawMaxLoss)
    if (!Number.isSafeInteger(parsedMaxLoss) || parsedMaxLoss < formMaxAnte.value) {
      formError.value = `单手封顶金额必须大于等于最大底注（>= ${formMaxAnte.value}）`
      return
    }
  }
  const parsedBettingTimeout = Number(formBettingTimeoutSeconds.value)
  if (!Number.isInteger(parsedBettingTimeout) || parsedBettingTimeout < 5 || parsedBettingTimeout > 120) {
    formError.value = '下注时间需为 5~120 秒之间的整数'
    return
  }
  if (formClearPassword.value && formPassword.value.trim()) {
    formError.value = '不能同时设置新密码和清除密码'
    return
  }
  if (formPassword.value.trim()) {
    const pwd = formPassword.value
    if (/\s/.test(pwd) || pwd.length < 4 || pwd.length > 32) {
      formError.value = '房间密码长度需为 4~32 位，且不能包含空白字符'
      return
    }
  }

  formLoading.value = true
  try {
    if (editingRoom.value) {
      await updateAdminRoomApi(editingRoom.value.id, {
        name: trimmedName,
        min_ante: formMinAnte.value,
        max_ante: formMaxAnte.value,
        dealer_min_chips: formDealerMinChips.value,
        max_loss_per_round: parsedMaxLoss !== null ? parsedMaxLoss : undefined,
        clear_max_loss_per_round: parsedMaxLoss === null && editingRoom.value.max_loss_per_round !== null,
        betting_timeout_seconds: parsedBettingTimeout,
        password: formPassword.value.trim() ? formPassword.value : undefined,
        clear_password: formClearPassword.value,
      })
      toast.success(`房间「${trimmedName}」配置已更新`)
    } else {
      await createAdminRoomApi({
        name: trimmedName,
        min_ante: formMinAnte.value,
        max_ante: formMaxAnte.value,
        dealer_min_chips: formDealerMinChips.value,
        max_loss_per_round: parsedMaxLoss,
        betting_timeout_seconds: parsedBettingTimeout,
        password: formPassword.value.trim() ? formPassword.value : null,
      })
      toast.success(`已创建新房间「${trimmedName}」`)
    }
    roomModalOpen.value = false
    await loadRooms()
    if (tableDrawerOpen.value && activeTableRoomId.value) {
      await loadTableSnapshot(activeTableRoomId.value, true)
    }
  } catch (err) {
    formError.value = extractApiError(err, editingRoom.value ? '更新房间失败' : '创建房间失败')
  } finally {
    formLoading.value = false
  }
}

// --- Live Table Drawer ---
function stopTablePolling() {
  if (tablePollTimer !== null) {
    window.clearInterval(tablePollTimer)
    tablePollTimer = null
  }
}

function startTablePolling() {
  stopTablePolling()
  if (!tableDrawerOpen.value || !tableAutoRefresh.value || !activeTableRoomId.value) return
  tablePollTimer = window.setInterval(() => {
    if (!document.hidden && activeTableRoomId.value) {
      void loadTableSnapshot(activeTableRoomId.value, true)
    }
  }, 3000)
}

async function loadTableSnapshot(roomId: number, silent = false) {
  if (!silent) {
    tableLoading.value = true
  }
  tableError.value = ''
  try {
    tableSnapshot.value = await fetchAdminTableApi(roomId)
  } catch (err) {
    tableError.value = extractApiError(err, '获取实时牌桌状态失败')
  } finally {
    tableLoading.value = false
  }
}

function openTableDrawer(roomId: number) {
  activeTableRoomId.value = roomId
  tableDrawerOpen.value = true
  tableSnapshot.value = null
  void loadTableSnapshot(roomId, false)
  startTablePolling()
}

function closeTableDrawer() {
  tableDrawerOpen.value = false
  stopTablePolling()
  if (route.query.table) {
    void router.replace({ name: 'admin-rooms' })
  }
}

watch([tableDrawerOpen, tableAutoRefresh], () => {
  if (tableDrawerOpen.value && tableAutoRefresh.value) {
    startTablePolling()
  } else {
    stopTablePolling()
  }
})

// --- Force Close Room ---
function openForceClose(room: { id: number; name: string }) {
  forceCloseTarget.value = room
  forceCloseError.value = ''
}

async function submitForceClose(payload: { reason: string }) {
  if (!forceCloseTarget.value) return
  forceCloseLoading.value = true
  forceCloseError.value = ''
  try {
    const res = await forceCloseRoomApi(forceCloseTarget.value.id, {
      reason: payload.reason || undefined,
    })
    const refundSummary =
      res.total_refunded > 0 ? `，已退还下注 ${formatNumber(res.total_refunded)} 筹码` : ''
    toast.success(
      `已强制关闭房间 #${res.room_id}（断开 ${res.disconnected_connections} 连接${refundSummary}）`
    )
    const closedId = forceCloseTarget.value.id
    forceCloseTarget.value = null
    await loadRooms()
    if (tableDrawerOpen.value && activeTableRoomId.value === closedId) {
      await loadTableSnapshot(closedId, true)
    }
  } catch (err) {
    forceCloseError.value = extractApiError(err, '强制关闭房间失败')
  } finally {
    forceCloseLoading.value = false
  }
}

// --- Reopen Room ---
function openReopenModal(target: { id: number; name: string }) {
  reopenTarget.value = target
  reopenError.value = ''
}

async function submitReopen(payload: { reason: string }) {
  if (!reopenTarget.value) return
  reopenLoading.value = true
  reopenError.value = ''
  try {
    const res = await reopenRoomApi(reopenTarget.value.id, {
      reason: payload.reason || undefined,
    })
    toast.success(`已重新开启房间 #${res.id}「${res.name}」，现已在玩家大厅展示`)
    const reopenedId = reopenTarget.value.id
    reopenTarget.value = null
    await loadRooms()
    if (tableDrawerOpen.value && activeTableRoomId.value === reopenedId) {
      await loadTableSnapshot(reopenedId, true)
    }
  } catch (err) {
    reopenError.value = extractApiError(err, '重新开启房间失败')
  } finally {
    reopenLoading.value = false
  }
}

// --- Abort Round ---
function openAbortRound() {
  if (!tableSnapshot.value) return
  abortRoundTarget.value = {
    id: tableSnapshot.value.room_id,
    name: tableSnapshot.value.room_name,
    phase: tableSnapshot.value.phase,
  }
  abortRoundError.value = ''
}

async function submitAbortRound(payload: { reason: string }) {
  if (!abortRoundTarget.value) return
  abortRoundLoading.value = true
  abortRoundError.value = ''
  try {
    const res = await abortTableRoundApi(abortRoundTarget.value.id, {
      reason: payload.reason || undefined,
    })
    toast.success(
      `已强制中止房间 #${res.room_id} 的 ${res.aborted_phase} 阶段对局，共退还 ${formatNumber(res.total_refunded)} 筹码`
    )
    const rid = abortRoundTarget.value.id
    abortRoundTarget.value = null
    await Promise.all([loadRooms(), loadTableSnapshot(rid, true)])
  } catch (err) {
    abortRoundError.value = extractApiError(err, '强制中止牌局失败')
  } finally {
    abortRoundLoading.value = false
  }
}

// --- Kick User ---
function openKickModal(target: {
  userId: number
  nickname: string
  username: string
  roleLabel: string
}) {
  if (!tableSnapshot.value) return
  kickTarget.value = {
    roomId: tableSnapshot.value.room_id,
    roomName: tableSnapshot.value.room_name,
    ...target,
  }
  kickError.value = ''
}

async function submitKick(payload: { reason: string }) {
  if (!kickTarget.value) return
  kickLoading.value = true
  kickError.value = ''
  try {
    const res = await kickTableUserApi(
      kickTarget.value.roomId,
      kickTarget.value.userId,
      payload.reason || undefined
    )
    toast.success(
      `已将 ${kickTarget.value.nickname} 移出房间 #${res.room_id}（断开 ${res.disconnected_connections} 连接）`
    )
    const rid = kickTarget.value.roomId
    kickTarget.value = null
    await Promise.all([loadRooms(), loadTableSnapshot(rid, true)])
  } catch (err) {
    kickError.value = extractApiError(err, '踢出玩家失败')
  } finally {
    kickLoading.value = false
  }
}

onMounted(() => {
  void loadRooms()
  const tableParam = Number(route.query.table)
  if (Number.isInteger(tableParam) && tableParam > 0) {
    openTableDrawer(tableParam)
  }
})

onBeforeUnmount(() => {
  stopTablePolling()
})
</script>

<template>
  <div class="space-y-5">
    <!-- Filter & Action bar -->
    <div class="admin-card p-4">
      <div class="flex flex-wrap items-end justify-between gap-3">
        <form class="flex flex-wrap items-end gap-3 flex-1" @submit.prevent="handleSearch">
          <div class="min-w-[200px] flex-1 max-w-sm">
            <label class="mb-1 block text-xs font-semibold text-slate-400">搜索房间</label>
            <input
              v-model="q"
              type="text"
              class="admin-input w-full"
              placeholder="房间名称关键字..."
            />
          </div>

          <div>
            <label class="mb-1 block text-xs font-semibold text-slate-400">房间状态</label>
            <select v-model="statusFilter" class="admin-select" @change="handleSearch">
              <option value="">全部状态</option>
              <option value="active">开放中 (active)</option>
              <option value="closed">已关闭 (closed)</option>
            </select>
          </div>

          <div class="flex items-center gap-2">
            <button type="submit" class="admin-btn-primary">查询</button>
            <button type="button" class="admin-btn-secondary" @click="handleResetFilters">重置</button>
          </div>
        </form>

        <button type="button" class="admin-btn-primary" @click="openCreateRoomModal">
          + 新建房间
        </button>
      </div>
    </div>

    <div
      v-if="listError"
      class="rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
    >
      {{ listError }}
    </div>

    <!-- Rooms Table -->
    <div class="admin-card overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full min-w-[1040px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-4 py-3 font-semibold">ID</th>
              <th class="px-4 py-3 font-semibold">房间名称</th>
              <th class="px-4 py-3 font-semibold">房间状态</th>
              <th class="px-4 py-3 font-semibold">底注范围 / 庄家门槛</th>
              <th class="px-4 py-3 font-semibold">实时牌桌状态</th>
              <th class="px-4 py-3 font-semibold">座位 / 在线</th>
              <th class="px-4 py-3 font-semibold">创建时间</th>
              <th class="px-4 py-3 text-right font-semibold">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && rooms.length === 0">
              <td colspan="8" class="px-4 py-10 text-center text-slate-400">正在加载房间列表...</td>
            </tr>
            <tr v-else-if="rooms.length === 0">
              <td colspan="8" class="px-4 py-10 text-center text-slate-500">暂无符合条件的房间</td>
            </tr>
            <tr
              v-for="room in rooms"
              :key="room.id"
              class="transition hover:bg-slate-800/40"
            >
              <td class="px-4 py-3 font-mono text-xs text-slate-400">#{{ room.id }}</td>
              <td class="px-4 py-3">
                <div class="flex items-center gap-1.5 font-medium text-slate-100">
                  <span>{{ room.name }}</span>
                  <span
                    v-if="room.is_private"
                    class="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300"
                    title="密码私密房"
                  >
                    🔒 私密
                  </span>
                </div>
                <div class="text-[11px] text-slate-500">
                  创建者：{{ room.creator_username || '系统默认' }}
                </div>
              </td>
              <td class="px-4 py-3">
                <span
                  class="inline-flex rounded-md border px-2 py-0.5 text-xs font-medium"
                  :class="roomStatusBadge(room.status).cls"
                >
                  {{ roomStatusBadge(room.status).label }}
                </span>
              </td>
              <td class="px-4 py-3 font-mono text-xs">
                <div class="text-slate-200">
                  {{ formatNumber(room.min_ante) }} ~ {{ formatNumber(room.max_ante) }}
                </div>
                <div class="text-[11px] text-slate-400">
                  上庄门槛 {{ formatNumber(room.dealer_min_chips) }}
                </div>
                <div class="text-[11px]" :class="room.max_loss_per_round != null ? 'text-rose-300' : 'text-slate-500'">
                  单手封顶 {{ room.max_loss_per_round != null ? formatNumber(room.max_loss_per_round) : '不限' }} · 下注 {{ room.betting_timeout_seconds }}s
                </div>
              </td>
              <td class="px-4 py-3 text-xs">
                <span
                  class="inline-flex rounded-md border px-2 py-0.5 font-medium"
                  :class="phaseBadge(room.phase).cls"
                >
                  {{ phaseBadge(room.phase).label }}
                </span>
                <div class="mt-1 text-[11px] text-slate-400">
                  庄家：
                  <span :class="room.has_dealer ? 'text-amber-300' : 'text-slate-500'">
                    {{ room.has_dealer ? room.dealer_nickname || '已入座' : '空庄' }}
                  </span>
                </div>
              </td>
              <td class="px-4 py-3 font-mono text-xs">
                <div class="text-slate-200">闲家 {{ room.player_count }} / {{ room.max_players }}</div>
                <div class="text-[11px] text-emerald-400">WS 连接 {{ room.online_connections }}</div>
              </td>
              <td class="px-4 py-3 font-mono text-xs text-slate-400">
                {{ formatDateTime(room.created_at) }}
              </td>
              <td class="px-4 py-3 text-right">
                <div class="inline-flex flex-wrap items-center justify-end gap-1.5">
                  <button
                    type="button"
                    class="admin-btn-secondary !border-sky-500/35 !px-2.5 !py-1 !text-xs !text-sky-300 hover:!bg-sky-950/50"
                    @click="openTableDrawer(room.id)"
                  >
                    实时牌桌
                  </button>
                  <button
                    type="button"
                    class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                    @click="openEditRoomModal(room)"
                  >
                    编辑
                  </button>
                  <button
                    v-if="room.status === 'active'"
                    type="button"
                    class="admin-btn-secondary !border-rose-500/35 !px-2.5 !py-1 !text-xs !text-rose-300 hover:!bg-rose-950/60"
                    @click="openForceClose({ id: room.id, name: room.name })"
                  >
                    强关房间
                  </button>
                  <button
                    v-else
                    type="button"
                    class="admin-btn-secondary !border-emerald-500/40 !px-2.5 !py-1 !text-xs !text-emerald-300 hover:!bg-emerald-950/50"
                    @click="openReopenModal({ id: room.id, name: room.name })"
                  >
                    重新开启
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
        @update:offset="(val) => { offset = val; loadRooms() }"
        @update:limit="(val) => { limit = val; offset = 0; loadRooms() }"
      />
    </div>

    <!-- Create / Edit Room Modal -->
    <Teleport to="body">
      <div
        v-if="roomModalOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        @click.self="!formLoading && (roomModalOpen = false)"
      >
        <div class="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
          <div class="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <h3 class="text-base font-bold text-slate-100">
              {{ editingRoom ? `编辑房间 #${editingRoom.id}` : '新建游戏房间' }}
            </h3>
            <button
              type="button"
              class="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              :disabled="formLoading"
              @click="roomModalOpen = false"
            >
              ✕
            </button>
          </div>

          <form class="space-y-4 px-5 py-4" @submit.prevent="submitRoomForm">
            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">房间名称 *</label>
              <input
                v-model="formName"
                type="text"
                maxlength="60"
                class="admin-input w-full"
                placeholder="例如：VIP 高倍贵宾厅"
                :disabled="formLoading"
              />
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label class="mb-1.5 block text-xs font-semibold text-slate-300">最小底注 *</label>
                <input
                  v-model.number="formMinAnte"
                  type="number"
                  min="1"
                  max="100000"
                  class="admin-input w-full font-mono"
                  :disabled="formLoading"
                />
              </div>
              <div>
                <label class="mb-1.5 block text-xs font-semibold text-slate-300">最大底注 *</label>
                <input
                  v-model.number="formMaxAnte"
                  type="number"
                  min="1"
                  max="1000000"
                  class="admin-input w-full font-mono"
                  :disabled="formLoading"
                />
              </div>
              <div>
                <label class="mb-1.5 block text-xs font-semibold text-slate-300">庄家门槛 *</label>
                <input
                  v-model.number="formDealerMinChips"
                  type="number"
                  min="100"
                  max="10000000"
                  class="admin-input w-full font-mono"
                  :disabled="formLoading"
                />
              </div>
            </div>
            <p class="text-[11px] text-slate-500">
              规则校验：最大底注 ≥ 最小底注；庄家最低门槛 ≥ 10 × 最小底注。
            </p>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label class="mb-1.5 block text-xs font-semibold text-slate-300">
                  单手赔付封顶（每人每局，可选）
                </label>
                <input
                  v-model="formMaxLossPerRound"
                  type="number"
                  :min="formMaxAnte"
                  max="100000000"
                  step="1"
                  class="admin-input w-full font-mono"
                  placeholder="留空表示不限制"
                  :disabled="formLoading"
                />
                <p class="mt-1 text-[11px] text-slate-500">
                  欧美单手封顶（≥ 最大底注），多人同赢各自独立封顶；清空恢复不限。
                </p>
              </div>
              <div>
                <label class="mb-1.5 block text-xs font-semibold text-slate-300">
                  下注时间（5~120 秒）*
                </label>
                <input
                  v-model.number="formBettingTimeoutSeconds"
                  type="number"
                  min="5"
                  max="120"
                  step="1"
                  class="admin-input w-full font-mono"
                  :disabled="formLoading"
                />
                <p class="mt-1 text-[11px] text-slate-500">
                  最低 5 秒，默认 20 秒。
                </p>
              </div>
            </div>

            <div>
              <label class="mb-1.5 block text-xs font-semibold text-slate-300">
                {{ editingRoom ? '重置房间密码（留空则保持不变）' : '房间密码（选填，留空为公开房）' }}
              </label>
              <input
                v-model="formPassword"
                type="password"
                maxlength="32"
                class="admin-input w-full"
                placeholder="4~32 位，不能包含空白字符"
                :disabled="formLoading || formClearPassword"
              />
            </div>

            <label
              v-if="editingRoom && editingRoom.is_private"
              class="flex cursor-pointer items-center gap-2 text-xs text-amber-300"
            >
              <input
                v-model="formClearPassword"
                type="checkbox"
                class="h-4 w-4 rounded border-slate-600 bg-slate-950 accent-amber-500"
                @change="formClearPassword && (formPassword = '')"
              />
              <span>清除当前房间密码（转为公开房间）</span>
            </label>

            <div
              v-if="formError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
            >
              {{ formError }}
            </div>

            <div class="flex justify-end gap-2 pt-2">
              <button
                type="button"
                class="admin-btn-secondary"
                :disabled="formLoading"
                @click="roomModalOpen = false"
              >
                取消
              </button>
              <button type="submit" class="admin-btn-primary" :disabled="formLoading">
                {{ formLoading ? '保存中...' : editingRoom ? '保存修改' : '创建房间' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Teleport>

    <!-- Live Table Detail Drawer -->
    <Teleport to="body">
      <div
        v-if="tableDrawerOpen"
        class="fixed inset-0 z-40 flex justify-end bg-black/70 backdrop-blur-sm"
        @click.self="closeTableDrawer"
      >
        <div class="flex h-full w-full max-w-4xl flex-col border-l border-slate-800 bg-slate-950 shadow-2xl">
          <!-- Drawer header -->
          <div class="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-6 py-4">
            <div>
              <div class="flex items-center gap-2">
                <h3 class="text-base font-bold text-slate-100">
                  实时牌桌监控
                  <span v-if="tableSnapshot" class="ml-1 text-amber-300">
                    {{ tableSnapshot.room_name }}
                  </span>
                </h3>
                <span
                  v-if="tableSnapshot"
                  class="rounded border px-2 py-0.5 text-xs font-medium"
                  :class="phaseBadge(tableSnapshot.phase).cls"
                >
                  {{ phaseBadge(tableSnapshot.phase).label }}
                </span>
                <span
                  v-if="tableSnapshot?.closed"
                  class="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-xs font-medium text-rose-300"
                >
                  已关闭
                </span>
              </div>
              <p v-if="tableSnapshot" class="mt-0.5 font-mono text-xs text-slate-400">
                Room #{{ tableSnapshot.room_id }} · 第 {{ tableSnapshot.round_seq }} 局
                <template v-if="tableSnapshot.current_round_id">
                  (Round ID #{{ tableSnapshot.current_round_id }})
                </template>
                · 在线连接 {{ tableSnapshot.online_connections }}（{{ tableSnapshot.online_user_ids.length }} 人）
                <template v-if="remainingSeconds !== null">
                  · 阶段倒计时 <span class="text-amber-300">{{ remainingSeconds }}s</span>
                </template>
              </p>
            </div>

            <div class="flex items-center gap-2">
              <label class="flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 text-xs text-slate-300">
                <input
                  v-model="tableAutoRefresh"
                  type="checkbox"
                  class="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 accent-amber-500"
                />
                <span>3s 刷新</span>
              </label>
              <button
                v-if="activeTableRoomId"
                type="button"
                class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                :disabled="tableLoading"
                @click="loadTableSnapshot(activeTableRoomId, false)"
              >
                刷新
              </button>
              <button
                type="button"
                class="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
                @click="closeTableDrawer"
              >
                ✕
              </button>
            </div>
          </div>

          <!-- Drawer body -->
          <div class="flex-1 space-y-5 overflow-y-auto p-6">
            <div v-if="tableLoading && !tableSnapshot" class="py-12 text-center text-sm text-slate-400">
              正在拉取实时牌桌快照...
            </div>
            <div
              v-else-if="tableError"
              class="rounded-lg border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
            >
              {{ tableError }}
            </div>

            <template v-else-if="tableSnapshot">
              <!-- High-risk Table Controls + Info -->
              <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/80 p-4">
                <div class="space-y-1 text-xs text-slate-300">
                  <div>
                    底注限额：<span class="font-mono text-amber-300">{{ formatNumber(tableSnapshot.min_ante) }} ~ {{ formatNumber(tableSnapshot.max_ante) }}</span>
                    · 庄家门槛：<span class="font-mono text-slate-200">{{ formatNumber(tableSnapshot.dealer_min_chips) }}</span>
                    · 单手封顶：<span class="font-mono" :class="tableSnapshot.max_loss_per_round != null ? 'text-rose-300' : 'text-slate-400'">{{ tableSnapshot.max_loss_per_round != null ? formatNumber(tableSnapshot.max_loss_per_round) : '不限' }}</span>
                    · 下注限时：<span class="font-mono text-sky-300">{{ tableSnapshot.betting_timeout_seconds }}s</span>
                  </div>
                  <div v-if="tableSnapshot.notice" class="text-slate-400">
                    牌桌提示：{{ tableSnapshot.notice }}
                  </div>
                  <div
                    v-if="tableSnapshot.live_cards_masked !== false"
                    class="text-[11px] text-emerald-300/85"
                  >
                    防作弊脱敏模式：进行中对局仅展示庄家 1 张明牌，其余暗牌与实时牌型已隐藏，摊牌结算后完整展示。
                  </div>
                  <div v-else class="text-[11px] text-amber-300/90">
                    ⚠️ 监管透视模式（ADMIN_EXPOSE_LIVE_CARDS=true）：展示实时底牌与牌型，所有查看行为均写入审计日志。
                  </div>
                </div>

                <div class="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="admin-btn-secondary !border-amber-500/45 !px-3 !py-1.5 !text-xs !text-amber-300 hover:!bg-amber-950/50"
                    :disabled="tableSnapshot.closed || tableSnapshot.phase === 'WAITING'"
                    :title="tableSnapshot.phase === 'WAITING' ? '当前处于等待阶段，无需中止牌局' : '中止当前牌局并退还已下筹码'"
                    @click="openAbortRound"
                  >
                    强制中止牌局
                  </button>
                  <button
                    v-if="!tableSnapshot.closed"
                    type="button"
                    class="admin-btn-danger !px-3 !py-1.5 !text-xs"
                    @click="openForceClose({ id: tableSnapshot.room_id, name: tableSnapshot.room_name })"
                  >
                    强制关闭房间
                  </button>
                  <button
                    v-else
                    type="button"
                    class="admin-btn-primary !px-3 !py-1.5 !text-xs"
                    @click="openReopenModal({ id: tableSnapshot.room_id, name: tableSnapshot.room_name })"
                  >
                    重新开启房间
                  </button>
                </div>
              </div>

              <!-- Dealer Seat -->
              <div class="rounded-xl border border-amber-500/30 bg-slate-900/80 p-4">
                <div class="mb-3 flex items-center justify-between">
                  <div class="flex items-center gap-2">
                    <span class="rounded bg-amber-500/20 px-2 py-0.5 text-xs font-bold text-amber-300">
                      庄家席位 (Seat 0)
                    </span>
                  </div>
                  <button
                    v-if="tableSnapshot.dealer"
                    type="button"
                    class="admin-btn-secondary !border-rose-500/35 !px-2.5 !py-1 !text-xs !text-rose-300 hover:!bg-rose-950/60"
                    :disabled="tableSnapshot.phase !== 'WAITING'"
                    :title="tableSnapshot.phase !== 'WAITING' ? '对局进行中不可直接踢人，请先强制中止牌局' : '将等待中的庄家移出房间'"
                    @click="
                      openKickModal({
                        userId: tableSnapshot.dealer.user_id,
                        nickname: tableSnapshot.dealer.nickname,
                        username: tableSnapshot.dealer.username,
                        roleLabel: '庄家',
                      })
                    "
                  >
                    踢出房间
                  </button>
                </div>

                <div v-if="!tableSnapshot.dealer" class="py-4 text-center text-xs text-slate-500">
                  当前庄家席位空缺
                </div>

                <div v-else class="flex flex-wrap items-center justify-between gap-4">
                  <div class="space-y-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <span
                        class="h-2 w-2 rounded-full"
                        :class="tableSnapshot.dealer.online ? 'bg-emerald-400' : 'bg-slate-600'"
                      />
                      <span class="font-semibold text-slate-100">{{ tableSnapshot.dealer.nickname }}</span>
                      <span class="font-mono text-xs text-slate-400">
                        @{{ tableSnapshot.dealer.username }} (#{{ tableSnapshot.dealer.user_id }})
                      </span>
                      <span
                        v-if="tableSnapshot.dealer.is_bot"
                        class="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
                      >
                        BOT
                      </span>
                      <span
                        v-if="tableSnapshot.dealer.is_ready"
                        class="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300"
                      >
                        已准备
                      </span>
                      <span
                        v-if="tableSnapshot.dealer.leave_after_round"
                        class="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300"
                      >
                        本局后离桌
                      </span>
                    </div>
                    <div class="text-xs text-slate-400">
                      当前筹码：<span class="font-mono font-semibold text-amber-300">{{ formatNumber(tableSnapshot.dealer.chips) }}</span>
                    </div>
                  </div>

                  <div class="flex flex-col items-end gap-1.5">
                    <CardBadgeList :cards="tableSnapshot.dealer.cards" empty-text="暂无手牌" />
                    <div
                      v-if="tableSnapshot.dealer.hand_rank"
                      class="flex items-center gap-1.5 text-[11px]"
                    >
                      <span class="rounded border border-amber-400/40 bg-amber-500/15 px-1.5 py-0.5 font-semibold text-amber-200">
                        {{ tableSnapshot.dealer.hand_rank }}
                      </span>
                      <span
                        v-if="tableSnapshot.dealer.qualified !== null && tableSnapshot.dealer.qualified !== undefined"
                        class="rounded border px-1.5 py-0.5 font-semibold"
                        :class="
                          tableSnapshot.dealer.qualified
                            ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                            : 'border-slate-600 bg-slate-800 text-slate-300'
                        "
                      >
                        {{ tableSnapshot.dealer.qualified ? '够格' : '不够格 (<A-K)' }}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 6 Player Seats -->
              <div>
                <h4 class="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
                  6 个闲家席位 (Seats 1 ~ 6)
                </h4>
                <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div
                    v-for="slot in tableSlots"
                    :key="slot.seatNo"
                    class="rounded-xl border p-4 transition"
                    :class="
                      slot.player
                        ? 'border-slate-800 bg-slate-900/80'
                        : 'border-dashed border-slate-800/80 bg-slate-950/50'
                    "
                  >
                    <div class="flex items-center justify-between gap-2">
                      <span class="font-mono text-xs font-semibold text-slate-400">
                        座位 #{{ slot.seatNo }}
                      </span>
                      <button
                        v-if="slot.player"
                        type="button"
                        class="admin-btn-secondary !border-rose-500/35 !px-2 !py-0.5 !text-[11px] !text-rose-300 hover:!bg-rose-950/60"
                        :disabled="tableSnapshot.phase !== 'WAITING' && slot.player.in_round"
                        :title="
                          tableSnapshot.phase !== 'WAITING' && slot.player.in_round
                            ? '该玩家正在本局游戏中，请先中止牌局后再踢出'
                            : '将该玩家移出房间'
                        "
                        @click="
                          openKickModal({
                            userId: slot.player.user_id,
                            nickname: slot.player.nickname,
                            username: slot.player.username,
                            roleLabel: `座位 #${slot.seatNo}`,
                          })
                        "
                      >
                        踢出
                      </button>
                    </div>

                    <div v-if="!slot.player" class="py-5 text-center text-xs text-slate-600">
                      空座位
                    </div>

                    <div v-else class="mt-2.5 space-y-2.5">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span
                          class="h-2 w-2 rounded-full"
                          :class="slot.player.online ? 'bg-emerald-400' : 'bg-slate-600'"
                        />
                        <span class="text-sm font-semibold text-slate-100">{{ slot.player.nickname }}</span>
                        <span class="font-mono text-xs text-slate-400">
                          @{{ slot.player.username }} (#{{ slot.player.user_id }})
                        </span>
                        <span
                          v-if="slot.player.is_bot"
                          class="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
                        >
                          BOT
                        </span>
                        <span
                          v-if="slot.player.in_round"
                          class="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300"
                        >
                          局中
                        </span>
                        <span
                          v-else-if="slot.player.is_ready"
                          class="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300"
                        >
                          已准备
                        </span>
                        <span
                          v-if="slot.player.leave_after_round"
                          class="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300"
                        >
                          本局后离桌
                        </span>
                      </div>

                      <div class="grid grid-cols-3 gap-2 rounded-lg bg-slate-950/70 px-3 py-2 text-xs">
                        <div>
                          <span class="text-[10px] text-slate-500">筹码</span>
                          <div class="font-mono font-semibold text-amber-300">
                            {{ formatNumber(slot.player.chips) }}
                          </div>
                        </div>
                        <div>
                          <span class="text-[10px] text-slate-500">底注 / 加注</span>
                          <div class="font-mono text-slate-200">
                            {{ formatNumber(slot.player.ante) }} / {{ formatNumber(slot.player.bet) }}
                          </div>
                        </div>
                        <div>
                          <span class="text-[10px] text-slate-500">决策</span>
                          <div class="text-sky-300">{{ actionLabel(slot.player.action) }}</div>
                        </div>
                      </div>

                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <CardBadgeList :cards="slot.player.cards" empty-text="暂无手牌" />
                        <span
                          v-if="slot.player.hand_rank"
                          class="rounded border border-amber-400/35 bg-amber-500/10 px-1.5 py-0.5 text-[11px] font-semibold text-amber-200"
                        >
                          {{ slot.player.hand_rank }}
                        </span>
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

    <!-- Force Close Room Confirm -->
    <ConfirmActionModal
      :open="Boolean(forceCloseTarget)"
      title="强制关闭房间"
      :description="forceCloseTarget ? `目标房间：${forceCloseTarget.name} (ID #${forceCloseTarget.id})` : ''"
      confirm-text="确认强制关闭"
      :danger="true"
      :loading="forceCloseLoading"
      :error="forceCloseError"
      reason-label="关房原因"
      default-reason="管理员强制关闭房间"
      :reason-required="true"
      :require-double-confirm="true"
      double-confirm-label="我确认强制关闭此房间：若存在进行中的牌局将立即中止并退还下注，同时断开所有房内 WebSocket 连接"
      @close="forceCloseTarget = null"
      @confirm="submitForceClose"
    />

    <!-- Reopen Room Confirm -->
    <ConfirmActionModal
      :open="Boolean(reopenTarget)"
      title="重新开启房间"
      :description="reopenTarget ? `目标房间：${reopenTarget.name} (ID #${reopenTarget.id})，恢复后将重新在玩家大厅显示并允许入座` : ''"
      confirm-text="确认重新开启"
      :danger="false"
      :loading="reopenLoading"
      :error="reopenError"
      reason-label="开启备注（可选）"
      reason-placeholder="如：维护完成恢复开放"
      default-reason="管理员重新开启房间"
      :reason-required="false"
      :require-double-confirm="false"
      @close="reopenTarget = null"
      @confirm="submitReopen"
    />

    <!-- Abort Round Confirm -->
    <ConfirmActionModal
      :open="Boolean(abortRoundTarget)"
      title="强制中止当前牌局"
      :description="abortRoundTarget ? `目标房间：${abortRoundTarget.name} (#${abortRoundTarget.id})，当前阶段：${abortRoundTarget.phase}` : ''"
      confirm-text="确认中止并退注"
      :danger="true"
      :loading="abortRoundLoading"
      :error="abortRoundError"
      reason-label="中止原因"
      default-reason="管理员中止本局"
      :reason-required="true"
      :require-double-confirm="true"
      double-confirm-label="我确认强制中止当前对局：所有玩家已扣除的底注与加注将原子退还，牌桌重置回等待阶段"
      @close="abortRoundTarget = null"
      @confirm="submitAbortRound"
    />

    <!-- Kick User Confirm -->
    <ConfirmActionModal
      :open="Boolean(kickTarget)"
      title="踢出房间玩家"
      :description="
        kickTarget
          ? `将 ${kickTarget.nickname} (@${kickTarget.username}, ${kickTarget.roleLabel}) 移出房间「${kickTarget.roomName}」`
          : ''
      "
      confirm-text="确认移出房间"
      :danger="true"
      :loading="kickLoading"
      :error="kickError"
      reason-label="移出原因"
      default-reason="管理员将你移出房间"
      :reason-required="true"
      :require-double-confirm="true"
      double-confirm-label="我确认将该玩家移出座位并断开其在该房间的 WebSocket 连接"
      @close="kickTarget = null"
      @confirm="submitKick"
    />
  </div>
</template>
