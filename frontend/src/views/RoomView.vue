<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, type RouteLocationRaw, useRoute, useRouter } from 'vue-router'
import {
  clearOwnedRoomPasswordHint,
  clearRoomToken,
  deleteRoomApi,
  fetchRoomApi,
  getOwnedRoomPasswordHint,
  getRoomToken,
  ownerKickUserApi,
  setOwnedRoomPasswordHint,
  setRoomToken,
  unlockRoomApi,
  updateRoomApi,
} from '../api/client'
import ActionBar from '../components/ActionBar.vue'
import AnimatedNumber from '../components/AnimatedNumber.vue'
import CountdownRing from '../components/CountdownRing.vue'
import DealerSeat from '../components/DealerSeat.vue'
import FloatingSuits from '../components/FloatingSuits.vue'
import PaytableModal from '../components/PaytableModal.vue'
import PlayerSeat from '../components/PlayerSeat.vue'
import TableLeftPanel from '../components/TableLeftPanel.vue'
import TableRightPanel from '../components/TableRightPanel.vue'
import WinOverlay from '../components/WinOverlay.vue'
import { useAuthStore } from '../stores/auth'
import { useTableStore } from '../stores/table'
import type { PlayerSettlementInfo, RoomSummary, RoomUpdatePayload } from '../types/game'
import { computeDealerRisk } from '../utils/dealerRisk'
import { buildInviteShareText, copyToClipboard } from '../utils/invite'
import { soundEngine } from '../utils/sound'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const table = useTableStore()

const showPaytable = ref(false)
const showVolumePopover = ref(false)
const showMoreMenu = ref(false)
const showReactions = ref(false)
const showDealerRiskPopover = ref(false)
const showShortcutsModal = ref(false)
const actionBarRef = ref<InstanceType<typeof ActionBar> | null>(null)
const stageMainRef = ref<HTMLElement | null>(null)
const dealerZoneRef = ref<HTMLElement | null>(null)
const playersZoneRef = ref<HTMLElement | null>(null)
const povFlipping = ref(false)
let povFlipTimer: number | null = null
let povCleanupTimer: number | null = null
let povScrollTimer: number | null = null
let hasSeenTableState = false
// Desktop sidebar visibility toggles (expanded by default on lg/xl)
const showLeftSidebar = ref(true)
const showRightSidebar = ref(true)
// Mobile / tablet slide-over drawers (< lg)
const mobileDrawer = ref<'left' | 'right' | null>(null)

// Room pre-flight access & private password unlock state
const roomMeta = ref<RoomSummary | null>(null)
const checkingAccess = ref(false)
const loadRoomError = ref('')
const needsPassword = ref(false)
const unlockPassword = ref('')
const showUnlockPassword = ref(false)
const unlocking = ref(false)
const unlockAction = ref<'spectate' | 'sit' | null>(null)
const unlockError = ref('')
const unlockRateLimited = ref(false)
const unlockErrorKey = ref(0)
const pendingAutoSit = ref(false)
const pendingAutoSitSeat = ref<number | null>(null)

// Friendly info toast & invite share modal state
const infoToast = ref<string | null>(null)
const showInviteModal = ref(false)
const includePwdInShare = ref(false)
const sharePwdInput = ref('')
const inviteCopiedMode = ref<'full' | 'link' | null>(null)
let infoToastTimer: number | null = null
let inviteCopiedTimer: number | null = null
let enterRequestSeq = 0

// Room owner governance modal state
const showOwnerModal = ref(false)
const showConfirmDissolveRoom = ref(false)
const ownerSaving = ref(false)
const ownerError = ref('')
const ownerKickingUserId = ref<number | null>(null)
const ownerDeleting = ref(false)
const ownerForm = ref<{
  name: string
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round: string | number
  betting_timeout_seconds: number
  password_mode: 'keep' | 'set' | 'clear'
  password: string
}>({
  name: '',
  min_ante: 10,
  max_ante: 100,
  dealer_min_chips: 2000,
  max_loss_per_round: '',
  betting_timeout_seconds: 15,
  password_mode: 'keep',
  password: '',
})

// Mid-round leave confirmation modal state
const showLeaveConfirm = ref(false)
const allowRouteLeave = ref(false)
let pendingLeaveTarget: RouteLocationRaw | null = null

const roomId = computed(() => Number(route.params.id))

const isPrivateRoom = computed(() => Boolean(roomMeta.value?.is_private))
const isRoomOwner = computed(() =>
  Boolean(
    table.state?.is_room_owner ||
      (roomMeta.value?.created_by != null && roomMeta.value.created_by === auth.user?.id)
  )
)
const hasResolvedRoomName = computed(() => Boolean(table.state?.room_name || roomMeta.value?.name))
const displayRoomName = computed(
  () => table.state?.room_name || roomMeta.value?.name || (Number.isFinite(roomId.value) ? `房间 #${roomId.value}` : '房间')
)
const seatedCountMeta = computed(() => {
  if (table.state) {
    return table.occupiedPlayerCount + (table.state.dealer ? 1 : 0)
  }
  if (!roomMeta.value) return 0
  return roomMeta.value.player_count + (roomMeta.value.has_dealer ? 1 : 0)
})

const inviteUrl = computed(() => {
  if (!Number.isInteger(roomId.value) || roomId.value < 1) return ''
  const resolved = router.resolve({ name: 'room', params: { id: roomId.value } })
  return new URL(resolved.href, window.location.origin).toString()
})

const inviteShareText = computed(() => {
  const rules = table.state?.rules
  return buildInviteShareText({
    roomId: roomId.value,
    roomName: displayRoomName.value,
    inviteUrl: inviteUrl.value,
    minAnte: rules?.min_ante ?? roomMeta.value?.min_ante,
    maxAnte: rules?.max_ante ?? roomMeta.value?.max_ante,
    dealerMinChips: rules?.dealer_min_chips ?? roomMeta.value?.dealer_min_chips,
    maxLossPerRound: rules ? rules.max_loss_per_round : roomMeta.value?.max_loss_per_round,
    bettingTimeoutSeconds: rules?.betting_timeout_seconds ?? roomMeta.value?.betting_timeout_seconds,
    seatedCount: seatedCountMeta.value,
    maxTotalSeats: (roomMeta.value?.max_players ?? 6) + 1,
    isPrivate: isPrivateRoom.value,
    includePassword: isRoomOwner.value && isPrivateRoom.value && includePwdInShare.value,
    passwordText: sharePwdInput.value.trim() || null,
  })
})

const ownerKickableMembers = computed(() => {
  const s = table.state
  const myId = auth.user?.id
  if (!s) return []
  const list: { userId: number; nickname: string; roleLabel: string; chips: number }[] = []
  if (s.dealer && !s.dealer.is_bot && s.dealer.user_id !== myId) {
    list.push({
      userId: s.dealer.user_id,
      nickname: s.dealer.nickname,
      roleLabel: '庄家',
      chips: s.dealer.chips,
    })
  }
  for (const p of s.players) {
    if (p && !p.is_bot && p.user_id !== myId) {
      list.push({
        userId: p.user_id,
        nickname: p.nickname,
        roleLabel: `${p.seat_no} 号闲家`,
        chips: p.chips,
      })
    }
  }
  return list
})

function showInfoToast(msg: string, durationMs = 3400) {
  infoToast.value = msg
  if (infoToastTimer) window.clearTimeout(infoToastTimer)
  infoToastTimer = window.setTimeout(() => {
    infoToast.value = null
  }, durationMs)
}

function openInviteModal() {
  if (!Number.isInteger(roomId.value) || roomId.value < 1) return
  const cachedPwd = getOwnedRoomPasswordHint(roomId.value) || ''
  sharePwdInput.value = cachedPwd
  includePwdInShare.value = Boolean(isRoomOwner.value && isPrivateRoom.value && cachedPwd)
  inviteCopiedMode.value = null
  showInviteModal.value = true
}

async function handleCopyInviteShare(mode: 'full' | 'link') {
  const text = mode === 'full' ? inviteShareText.value : inviteUrl.value
  if (!text) return
  const ok = await copyToClipboard(text)
  if (!ok) {
    showInfoToast('自动复制失败，请手动选中上方文案复制', 4200)
    return
  }
  inviteCopiedMode.value = mode
  if (inviteCopiedTimer) window.clearTimeout(inviteCopiedTimer)
  inviteCopiedTimer = window.setTimeout(() => {
    inviteCopiedMode.value = null
  }, 2000)
  showInfoToast(mode === 'full' ? '已复制完整邀请文案，快发给好友吧' : '已复制直达链接')
}

function openOwnerModal() {
  if (!isRoomOwner.value) return
  const s = table.state
  const meta = roomMeta.value
  ownerForm.value = {
    name: s?.room_name || meta?.name || '',
    min_ante: s?.rules.min_ante ?? meta?.min_ante ?? 10,
    max_ante: s?.rules.max_ante ?? meta?.max_ante ?? 100,
    dealer_min_chips: s?.rules.dealer_min_chips ?? meta?.dealer_min_chips ?? 2000,
    max_loss_per_round:
      (s ? s.rules.max_loss_per_round : meta?.max_loss_per_round) ?? '',
    betting_timeout_seconds: s?.rules.betting_timeout_seconds ?? meta?.betting_timeout_seconds ?? 15,
    password_mode: 'keep',
    password: '',
  }
  ownerError.value = ''
  showOwnerModal.value = true
}

async function handleSaveOwnerSettings() {
  if (ownerSaving.value || !Number.isInteger(roomId.value)) return
  ownerError.value = ''
  const name = ownerForm.value.name.trim()
  if (!name) {
    ownerError.value = '房间名称不能为空'
    return
  }
  const waiting = !table.state || table.state.phase === 'WAITING'
  if (waiting && ownerForm.value.max_ante < ownerForm.value.min_ante) {
    ownerError.value = '最高底注不能小于最低底注'
    return
  }
  const pwdMode = ownerForm.value.password_mode
  const trimmedPwd = ownerForm.value.password.trim()
  if (pwdMode === 'set' && (trimmedPwd.length < 4 || trimmedPwd.length > 32)) {
    ownerError.value = '房间密码长度需为 4~32 位'
    return
  }

  const payload: RoomUpdatePayload = {
    name,
    password_mode: pwdMode,
  }
  if (pwdMode === 'set') {
    payload.password = trimmedPwd
  }
  if (waiting) {
    const minAnte = Math.floor(Number(ownerForm.value.min_ante))
    const maxAnte = Math.floor(Number(ownerForm.value.max_ante))
    const dealerMin = Math.floor(Number(ownerForm.value.dealer_min_chips))
    const timeoutSec = Math.floor(Number(ownerForm.value.betting_timeout_seconds))
    if (!Number.isFinite(minAnte) || minAnte < 1) {
      ownerError.value = '最低底注须为正整数'
      return
    }
    if (!Number.isFinite(maxAnte) || maxAnte < minAnte) {
      ownerError.value = '最高底注不能小于最低底注'
      return
    }
    if (!Number.isFinite(dealerMin) || dealerMin < Math.max(100, minAnte * 10)) {
      ownerError.value = `上庄门槛不能小于最低底注的 10 倍（≥ ${Math.max(100, minAnte * 10).toLocaleString()}）`
      return
    }
    if (!Number.isFinite(timeoutSec) || timeoutSec < 5 || timeoutSec > 120) {
      ownerError.value = '下注时限须为 5~120 秒之间的整数'
      return
    }
    payload.min_ante = minAnte
    payload.max_ante = maxAnte
    payload.dealer_min_chips = dealerMin
    payload.betting_timeout_seconds = timeoutSec
    const rawCap = String(ownerForm.value.max_loss_per_round ?? '').trim()
    if (!rawCap) {
      payload.clear_max_loss_per_round = true
    } else {
      const capNum = Math.floor(Number(rawCap))
      if (!Number.isFinite(capNum) || capNum < maxAnte) {
        ownerError.value = `单手赔付封顶须为不小于最高底注（≥ ${maxAnte.toLocaleString()}）的整数，或留空不封顶`
        return
      }
      payload.max_loss_per_round = capNum
    }
  }

  ownerSaving.value = true
  try {
    const updated = await updateRoomApi(roomId.value, payload)
    roomMeta.value = updated
    if (pwdMode === 'set') {
      setOwnedRoomPasswordHint(roomId.value, trimmedPwd)
    } else if (pwdMode === 'clear') {
      clearOwnedRoomPasswordHint(roomId.value)
    }
    showOwnerModal.value = false
    showInfoToast(
      pwdMode === 'set'
        ? '房间设置已更新，旧访问通行证已失效'
        : pwdMode === 'clear'
          ? '房间已改为公开房，设置已同步'
          : '房间配置已保存并实时同步',
      3800
    )
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string | { msg?: string }[] } } })?.response?.data?.detail
    ownerError.value = Array.isArray(detail)
      ? detail.map((d) => d.msg).join('；')
      : typeof detail === 'string' && detail
        ? detail
        : '保存房间配置失败，请检查参数后重试'
  } finally {
    ownerSaving.value = false
  }
}

async function handleOwnerKick(userId: number, nickname: string) {
  if (ownerKickingUserId.value !== null || !Number.isInteger(roomId.value)) return
  ownerError.value = ''
  ownerKickingUserId.value = userId
  try {
    await ownerKickUserApi(roomId.value, userId)
    showInfoToast(`已将「${nickname}」移出房间`)
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ownerError.value = typeof detail === 'string' && detail ? detail : '移出玩家失败'
  } finally {
    ownerKickingUserId.value = null
  }
}

function requestOwnerDeleteRoom() {
  if (ownerDeleting.value || !Number.isInteger(roomId.value)) return
  ownerError.value = ''
  if (table.state && table.state.phase !== 'WAITING') {
    ownerError.value = '牌局进行中，请等待本局结束后再解散房间'
    return
  }
  if (ownerKickableMembers.value.length > 0) {
    ownerError.value = '请先等待其他玩家离座或将其移出房间后再解散'
    return
  }
  showConfirmDissolveRoom.value = true
}

async function confirmOwnerDeleteRoom() {
  if (ownerDeleting.value || !Number.isInteger(roomId.value)) return
  ownerError.value = ''
  ownerDeleting.value = true
  try {
    if (table.state?.my_role !== null) {
      table.leaveSeat()
      await new Promise((resolve) => window.setTimeout(resolve, 220))
    }
    await deleteRoomApi(roomId.value)
    clearOwnedRoomPasswordHint(roomId.value)
    clearRoomToken(roomId.value)
    showConfirmDissolveRoom.value = false
    showOwnerModal.value = false
    table.disconnect()
    void router.push({ name: 'lobby' })
  } catch (err: unknown) {
    showConfirmDissolveRoom.value = false
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ownerError.value = typeof detail === 'string' && detail ? detail : '解散房间失败，请稍后重试'
  } finally {
    ownerDeleting.value = false
  }
}

function handleSendReaction(reactionId: string) {
  table.sendReaction(reactionId)
  showReactions.value = false
}

async function enterRoom(id: number) {
  enterRequestSeq += 1
  const reqSeq = enterRequestSeq
  table.disconnect()
  roomMeta.value = null
  loadRoomError.value = ''
  needsPassword.value = false
  unlockPassword.value = ''
  showUnlockPassword.value = false
  unlockError.value = ''
  unlockRateLimited.value = false
  unlockAction.value = null
  pendingAutoSit.value = false
  pendingAutoSitSeat.value = null
  showInviteModal.value = false
  showOwnerModal.value = false
  showReactions.value = false

  if (!Number.isInteger(id) || id < 1) {
    loadRoomError.value = '无效的房间号，请检查链接后重试'
    return
  }

  const shouldAutoSitFromQuery = route.query.autosit === '1'
  const rawSeat = Number(route.query.seat)
  const parsedSeat = Number.isInteger(rawSeat) && rawSeat >= 1 && rawSeat <= 6 ? rawSeat : null
  if (shouldAutoSitFromQuery || route.query.seat !== undefined) {
    void router.replace({ name: 'room', params: { id } })
  }

  checkingAccess.value = true
  try {
    const meta = await fetchRoomApi(id)
    if (reqSeq !== enterRequestSeq) return
    roomMeta.value = meta
    if (meta.has_access) {
      needsPassword.value = false
      if (shouldAutoSitFromQuery) {
        pendingAutoSit.value = true
        pendingAutoSitSeat.value = parsedSeat
      }
      table.connect(id, getRoomToken(id))
    } else if (meta.is_private) {
      clearRoomToken(id)
      needsPassword.value = true
    } else {
      if (shouldAutoSitFromQuery) {
        pendingAutoSit.value = true
        pendingAutoSitSeat.value = parsedSeat
      }
      table.connect(id, getRoomToken(id))
    }
  } catch (err: unknown) {
    if (reqSeq !== enterRequestSeq) return
    const response = (err as { response?: { status?: number; data?: { detail?: string } } })?.response
    if (response?.status === 401) {
      return
    }
    if (response?.status === 404) {
      loadRoomError.value = response?.data?.detail || '该房间不存在或已关闭'
    } else {
      loadRoomError.value = response?.data?.detail || '获取房间信息失败，请检查网络后重试'
    }
  } finally {
    if (reqSeq === enterRequestSeq) {
      checkingAccess.value = false
    }
  }
}

async function handleUnlock(mode: 'spectate' | 'sit') {
  if (unlocking.value) return
  unlockError.value = ''
  unlockRateLimited.value = false
  const pwd = unlockPassword.value
  if (!pwd) {
    unlockError.value = '请输入房间密码'
    unlockErrorKey.value += 1
    return
  }

  const targetRoomId = roomId.value
  unlocking.value = true
  unlockAction.value = mode
  try {
    const res = await unlockRoomApi(targetRoomId, pwd)
    if (targetRoomId !== roomId.value) return
    setRoomToken(targetRoomId, res.room_token)
    if (roomMeta.value) {
      roomMeta.value = { ...roomMeta.value, has_access: true }
    }
    unlockPassword.value = ''
    showUnlockPassword.value = false
    needsPassword.value = false
    pendingAutoSit.value = mode === 'sit'
    table.connect(targetRoomId, res.room_token)
  } catch (err: unknown) {
    const response = (
      err as { response?: { status?: number; data?: { detail?: string | { msg?: string }[] } } }
    )?.response
    const status = response?.status
    const detail = response?.data?.detail
    const is429 = status === 429
    unlockRateLimited.value = is429
    if (Array.isArray(detail)) {
      unlockError.value = detail.map((d) => d.msg).join('；')
    } else if (typeof detail === 'string' && detail) {
      unlockError.value = detail
    } else if (is429) {
      unlockError.value = '密码尝试过于频繁，请稍后再试'
    } else if (status === 403) {
      unlockError.value = '房间密码错误，请核对后重试'
    } else if (status === 404) {
      loadRoomError.value = '该房间不存在或已关闭'
      needsPassword.value = false
      return
    } else {
      unlockError.value = '验证失败，请稍后重试'
    }
    unlockErrorKey.value += 1
  } finally {
    unlocking.value = false
    unlockAction.value = null
  }
}

const allSeatNos = [1, 2, 3, 4, 5, 6] as const

const visibleSeatNos = computed(() => {
  const s = table.state
  if (!s) return []
  if (s.phase === 'WAITING') return [...allSeatNos]
  return allSeatNos.filter((seatNo) => s.players[seatNo - 1] !== null)
})

const firstEmptySeatNo = computed(() => {
  const s = table.state
  if (!s) return null
  return allSeatNos.find((seatNo) => s.players[seatNo - 1] === null) ?? null
})

const bumpableBotSeatNo = computed(() => {
  const s = table.state
  if (!s) return null
  return (
    allSeatNos.find((seatNo) => {
      const seat = s.players[seatNo - 1]
      if (!seat || !seat.is_bot) return false
      return s.phase === 'WAITING' || !seat.in_round || (s.phase === 'BETTING' && seat.ante === 0)
    }) ?? null
  )
})

const showRoomReliefButton = computed(() => {
  const relief = auth.reliefStatus
  const chips = auth.user?.chips ?? 0
  if (!relief || !relief.enabled) return false
  if (isInActiveRound.value) return false
  return chips < relief.threshold && relief.remaining_today > 0
})

async function handleClaimRelief() {
  try {
    const res = await auth.claimRelief()
    if (res) {
      soundEngine.playWin()
      showInfoToast(res.message, 4200)
    }
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    showInfoToast(typeof detail === 'string' && detail ? detail : '暂时无法领取救济金', 3600)
    void auth.refreshReliefStatus()
  }
}

function handleHeaderVolumeInput(event: Event) {
  const val = Number((event.target as HTMLInputElement).value)
  if (Number.isFinite(val)) {
    table.setVolume(Math.max(0, Math.min(1, val / 100)), { preview: true })
  }
}

/** Responsive grid layout: spacious for 1~2 player tables, balanced for 3~6 players inside 3-column stage. */
const seatsGridClass = computed(() => {
  const count = visibleSeatNos.value.length
  if (count <= 1) return 'grid-cols-1 max-w-xl mx-auto w-full'
  if (count === 2) return 'grid-cols-1 sm:grid-cols-2 max-w-4xl mx-auto w-full'
  if (count === 4) return 'grid-cols-1 sm:grid-cols-2 max-w-4xl mx-auto w-full'
  if (count === 3) return 'grid-cols-1 sm:grid-cols-2 2xl:grid-cols-3 max-w-5xl mx-auto w-full'
  return 'grid-cols-1 sm:grid-cols-2 2xl:grid-cols-3 w-full'
})

/** Larger cards for 1~2 player rounds so the center table feels generous and rich. */
const playerCardSize = computed<'sm' | 'md'>(() =>
  visibleSeatNos.value.length <= 2 ? 'md' : 'sm'
)

const viewState = computed(() => table.displayState ?? table.state)

const isDealerPov = computed(
  () => viewState.value?.my_role === 'dealer' && table.dealerFirstPerson
)

const dealerRiskMetrics = computed(() => {
  const s = viewState.value
  if (!s || s.my_role !== 'dealer') return null
  return computeDealerRisk(s.dealer, s.players, s.rules, s.phase)
})

const dealerConsoleSummary = computed(() => {
  const s = viewState.value
  if (!s || s.my_role !== 'dealer') return null
  const seated = s.players.filter((p): p is NonNullable<typeof p> => p !== null)
  const inRound = seated.filter((p) => p.in_round)
  return {
    readyCount: seated.filter((p) => p.is_ready).length,
    seatedCount: seated.length,
    inRoundCount: inRound.length,
    betCount: inRound.filter((p) => p.ante > 0).length,
    callCount: inRound.filter((p) => p.action === 'call').length,
    foldCount: inRound.filter((p) => p.action === 'fold' || p.action === 'timeout_fold').length,
    pendingCount: inRound.filter((p) => p.ante > 0 && p.action === null).length,
    totalPot: table.totalTablePot,
  }
})

const showdownDealerText = computed(() => {
  const s = table.state
  if (!s || s.phase !== 'SHOWDOWN') return null
  const settled = s.last_settlement
  if (!settled) return null
  if (table.showdown.active && !table.showdown.qualifyRevealed) {
    return table.showdown.dealerFifthSuspense
      ? '✨ 关键第 5 张 · 正在检验庄家是否够格…'
      : `庄家逐张开牌中 (${table.showdown.dealerRevealedCount}/5)…`
  }
  const allFolded =
    settled.players.length > 0 &&
    settled.players.every((p) => p.action === 'fold' || p.action === 'timeout_fold' || p.result_code === 'fold')
  const qual = allFolded
    ? '全员弃牌收池'
    : settled.dealer_qualified
      ? '够格'
      : '不够格 (<A-K)'
  if (table.showdown.active && !table.showdown.dealerResultRevealed) {
    return `庄家【${settled.dealer_hand_rank_zh}】· ${qual}`
  }
  const sign = settled.dealer_net_profit >= 0 ? '+' : ''
  return `庄家【${settled.dealer_hand_rank_zh}】· ${qual} · 本局 ${sign}${settled.dealer_net_profit.toLocaleString()}`
})

const chipFlowPointsDown = computed(() => {
  const flow = table.showdown.chipFlow
  if (!flow) return false
  const isCollect = flow.direction === 'to-dealer'
  return isDealerPov.value ? isCollect : !isCollect
})

function handleToggleDealerPov() {
  if (viewState.value?.my_role !== 'dealer') return
  table.toggleDealerFirstPerson()
}

function clearPovTimers() {
  if (povFlipTimer) window.clearTimeout(povFlipTimer)
  if (povCleanupTimer) window.clearTimeout(povCleanupTimer)
  if (povScrollTimer) window.clearTimeout(povScrollTimer)
  povFlipTimer = null
  povCleanupTimer = null
  povScrollTimer = null
}

watch(
  () => Boolean(viewState.value),
  (loaded) => {
    if (!loaded) {
      hasSeenTableState = false
    } else if (!hasSeenTableState) {
      window.setTimeout(() => {
        hasSeenTableState = true
      }, 250)
    }
  },
  { immediate: true }
)

// True FLIP layout glide + subtle 3D camera-tilt transition when entering/exiting Dealer POV
watch(
  isDealerPov,
  async (nextPov) => {
    const dealerEl = dealerZoneRef.value
    const playersEl = playersZoneRef.value
    const dFirst = dealerEl?.getBoundingClientRect() ?? null
    const pFirst = playersEl?.getBoundingClientRect() ?? null
    const reduceMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    await nextTick()

    if (hasSeenTableState) {
      if (nextPov) {
        showInfoToast('👑 已切换至庄家第一视角（可按 V 或点击顶栏切换）', 2600)
      } else if (viewState.value?.my_role === 'dealer') {
        showInfoToast('👁️ 已切回经典俯视视角（庄家在上）', 2400)
      }
    }

    clearPovTimers()

    if (!reduceMotion && dealerEl && playersEl && dFirst && pFirst) {
      const dLast = dealerEl.getBoundingClientRect()
      const pLast = playersEl.getBoundingClientRect()
      const dyDealer = dFirst.top - dLast.top
      const dyPlayers = pFirst.top - pLast.top

      if (Math.abs(dyDealer) > 2 || Math.abs(dyPlayers) > 2) {
        dealerEl.style.transition = 'none'
        playersEl.style.transition = 'none'
        dealerEl.style.transform = `translateY(${dyDealer}px)`
        playersEl.style.transform = `translateY(${dyPlayers}px)`
        dealerEl.style.willChange = 'transform'
        playersEl.style.willChange = 'transform'

        // Force layout reflow so browser commits the inverted start coordinates
        void dealerEl.offsetHeight

        window.requestAnimationFrame(() => {
          const ease = 'transform 460ms cubic-bezier(0.22, 1, 0.36, 1)'
          dealerEl.style.transition = ease
          playersEl.style.transition = ease
          dealerEl.style.transform = 'translateY(0)'
          playersEl.style.transform = 'translateY(0)'
        })

        povCleanupTimer = window.setTimeout(() => {
          dealerEl.style.transition = ''
          playersEl.style.transition = ''
          dealerEl.style.transform = ''
          playersEl.style.transform = ''
          dealerEl.style.willChange = ''
          playersEl.style.willChange = ''
          povCleanupTimer = null
        }, 500)
      }

      povFlipping.value = true
      povFlipTimer = window.setTimeout(() => {
        povFlipping.value = false
        povFlipTimer = null
      }, 540)
    }

    // On mobile/compact viewports where stage scrolls vertically, smoothly bring bottom dealer bank into view
    if (nextPov && stageMainRef.value && dealerEl) {
      povScrollTimer = window.setTimeout(() => {
        const mainEl = stageMainRef.value
        if (mainEl && mainEl.scrollHeight > mainEl.clientHeight + 24) {
          dealerEl.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'end' })
        }
        povScrollTimer = null
      }, 220)
    }
  },
  { flush: 'pre' }
)

const canDealerStart = computed(() => {
  const s = table.state
  if (!s || s.phase !== 'WAITING' || !s.dealer) return false
  if (s.dealer.chips < s.rules.dealer_min_chips) return false
  return s.players.some((p) => p !== null && p.is_ready)
})

const phaseBadge = computed(() => {
  const p = table.state?.phase ?? 'WAITING'
  if (p === 'SHOWDOWN' && table.showdown.active) {
    const stageMap: Record<string, { text: string; icon: string; cls: string }> = {
      lock: { text: '买定离手', icon: '🔒', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/70' },
      reveal: { text: '庄家逐张开牌', icon: '🃏', cls: 'bg-amber-500/25 text-amber-100 border-amber-300/80 shadow-[0_0_22px_rgba(251,191,36,0.3)]' },
      qualify: { text: '判定庄家资格', icon: '⚖️', cls: 'bg-sky-500/20 text-sky-200 border-sky-400/70 shadow-[0_0_20px_rgba(56,189,248,0.28)]' },
      collect: { text: '先收失利筹码', icon: '🪙', cls: 'bg-rose-500/20 text-rose-200 border-rose-400/70 shadow-[0_0_20px_rgba(244,63,94,0.28)]' },
      payout: { text: '逐席比牌派彩', icon: '✨', cls: 'bg-emerald-500/25 text-emerald-200 border-emerald-400/80 shadow-[0_0_24px_rgba(52,211,153,0.35)]' },
      summary: { text: '摊牌结算完成', icon: '🏆', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-400/70 shadow-[0_0_20px_rgba(52,211,153,0.3)]' },
    }
    return stageMap[table.showdown.stage] ?? stageMap.summary
  }
  const map: Record<string, { text: string; icon: string; cls: string }> = {
    WAITING: { text: '等待开局', icon: '⏳', cls: 'bg-slate-900/85 text-slate-200 border-slate-500/60' },
    BETTING: { text: '下注阶段 (Ante)', icon: '🪙', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/70 shadow-[0_0_20px_rgba(251,191,36,0.25)]' },
    ACTION: { text: '闲家决策 (加注/弃牌)', icon: '🤔', cls: 'bg-sky-500/20 text-sky-200 border-sky-400/70 shadow-[0_0_20px_rgba(56,189,248,0.25)]' },
    SHOWDOWN: { text: '摊牌结算', icon: '🃏', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-400/70 shadow-[0_0_20px_rgba(52,211,153,0.3)]' },
  }
  return map[p] || map.WAITING
})

const countdownTotal = computed(() => {
  const s = table.state
  if (!s) return 0
  if (s.phase === 'BETTING') return s.rules.betting_timeout_seconds
  if (s.phase === 'ACTION') return s.rules.action_timeout_seconds
  return Math.max(table.remainingSeconds, 1)
})

/* ---------- Phase announcement banner (omit SHOWDOWN so it never blocks staggered card reveal) ---------- */
const PHASE_ANNOUNCE: Record<string, { title: string; sub: string; cls: string }> = {
  BETTING: { title: '请下底注', sub: 'PLACE YOUR ANTE', cls: 'from-amber-200 via-amber-400 to-amber-600' },
  ACTION: { title: '发牌完毕', sub: 'CALL OR FOLD', cls: 'from-sky-200 via-sky-400 to-indigo-500' },
}
const announce = ref<{ key: number; title: string; sub: string; cls: string } | null>(null)
let announceTimer: number | null = null
let announceSeq = 0

watch(
  () => table.state?.phase,
  (phase, oldPhase) => {
    if (!phase || !oldPhase || phase === oldPhase) return
    const info = PHASE_ANNOUNCE[phase]
    if (!info) {
      announce.value = null
      return
    }
    announceSeq += 1
    announce.value = { key: announceSeq, ...info }
    if (announceTimer) window.clearTimeout(announceTimer)
    announceTimer = window.setTimeout(() => (announce.value = null), 1150)
  }
)

function settlementForSeat(seatNo: number): PlayerSettlementInfo | null {
  const settled = table.state?.last_settlement
  if (!settled) return null
  if (table.showdown.active && !table.showdown.revealedSeats[seatNo]) {
    return null
  }
  return settled.players.find((p) => p.seat_no === seatNo) ?? null
}

// Auto-sit on the preferred/first empty (or bumpable AI) player seat right after receiving the first room_state frame
watch(
  () => table.state,
  (newState) => {
    if (!pendingAutoSit.value || !newState || newState.room_id !== roomId.value) return
    pendingAutoSit.value = false
    const preferredSeat = pendingAutoSitSeat.value
    pendingAutoSitSeat.value = null
    if (newState.my_role !== null) return
    let targetSeat: number | null = null
    if (preferredSeat !== null && preferredSeat >= 1 && preferredSeat <= 6) {
      const existing = newState.players[preferredSeat - 1]
      const bumpable =
        existing !== null &&
        existing.is_bot &&
        (newState.phase === 'WAITING' ||
          !existing.in_round ||
          (newState.phase === 'BETTING' && existing.ante === 0))
      if (existing === null || bumpable) {
        targetSeat = preferredSeat
      }
    }
    if (targetSeat === null) {
      targetSeat =
        allSeatNos.find((seatNo) => newState.players[seatNo - 1] === null) ??
        bumpableBotSeatNo.value
    }
    if (targetSeat !== null) {
      table.sitPlayer(targetSeat)
    } else {
      showInfoToast('当前闲家席位已满，已自动为您进入观战模式')
    }
  }
)

// React to WebSocket close code 4005 (room password required / token expired)
watch(
  () => table.roomAccessRequired,
  async (required) => {
    if (!required) return
    pendingAutoSit.value = false
    needsPassword.value = true
    unlockError.value =
      table.roomAccessError || '该私密房间需要密码验证，或访问通行证已过期，请重新输入密码'
    unlockRateLimited.value = false
    unlockErrorKey.value += 1
    if (Number.isInteger(roomId.value) && roomId.value >= 1) {
      try {
        const latest = await fetchRoomApi(roomId.value)
        roomMeta.value = latest
      } catch {
        // Keep existing roomMeta snapshot if refresh fails
      }
    }
  }
)

const isInActiveRound = computed(() => {
  const s = table.state
  if (!s || s.my_role === null) return false
  if (s.my_role === 'dealer') {
    return s.phase !== 'WAITING'
  }
  const seat = s.my_seat_no ? s.players[s.my_seat_no - 1] ?? null : null
  return Boolean(
    seat &&
    seat.in_round &&
    seat.ante > 0 &&
    (s.phase === 'BETTING' || s.phase === 'ACTION')
  )
})

const canScheduleDealerLeave = computed(
  () =>
    table.state?.my_role === 'dealer' &&
    table.state.phase !== 'WAITING' &&
    Boolean(table.state.dealer && !table.state.dealer.leave_after_round)
)

function openLeaveConfirm(target: RouteLocationRaw) {
  pendingLeaveTarget = target
  showLeaveConfirm.value = true
}

function cancelLeaveRoom() {
  showLeaveConfirm.value = false
  pendingLeaveTarget = null
}

function scheduleDealerLeaveAndStay() {
  table.leaveSeat()
  showLeaveConfirm.value = false
  pendingLeaveTarget = null
  showInfoToast('已为您预约本局结束后下庄')
}

function confirmLeaveRoom() {
  const target = pendingLeaveTarget ?? { name: 'lobby' }
  showLeaveConfirm.value = false
  pendingLeaveTarget = null
  allowRouteLeave.value = true
  void router.push(target)
}

function handleBackToLobby() {
  if (isInActiveRound.value) {
    openLeaveConfirm({ name: 'lobby' })
    return
  }
  if (table.state?.phase === 'WAITING' && table.state.my_role !== null) {
    table.leaveSeat()
    window.setTimeout(() => {
      void router.push({ name: 'lobby' })
    }, 80)
    return
  }
  void router.push({ name: 'lobby' })
}

function handleBeforeUnload(event: BeforeUnloadEvent) {
  if (!isInActiveRound.value) return
  event.preventDefault()
  event.returnValue = ''
}

function handleGlobalClick() {
  if (showVolumePopover.value) {
    showVolumePopover.value = false
  }
  if (showMoreMenu.value) {
    showMoreMenu.value = false
  }
  if (showReactions.value) {
    showReactions.value = false
  }
  if (showDealerRiskPopover.value) {
    showDealerRiskPopover.value = false
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (showConfirmDissolveRoom.value) showConfirmDissolveRoom.value = false
    if (showVolumePopover.value) showVolumePopover.value = false
    if (showMoreMenu.value) showMoreMenu.value = false
    if (showReactions.value) showReactions.value = false
    if (showDealerRiskPopover.value) showDealerRiskPopover.value = false
    if (showShortcutsModal.value) showShortcutsModal.value = false
    if (showInviteModal.value) showInviteModal.value = false
    if (showOwnerModal.value) showOwnerModal.value = false
    if (showPaytable.value) showPaytable.value = false
    return
  }

  if (event.ctrlKey || event.metaKey || event.altKey) return

  const target = event.target as HTMLElement | null
  if (
    target &&
    (target.tagName === 'INPUT' ||
      target.tagName === 'TEXTAREA' ||
      target.tagName === 'SELECT' ||
      target.isContentEditable)
  ) {
    return
  }

  if (
    needsPassword.value ||
    showLeaveConfirm.value ||
    showConfirmDissolveRoom.value ||
    showOwnerModal.value ||
    showInviteModal.value ||
    showPaytable.value ||
    Boolean(table.otherRoomSeatConflict)
  ) {
    return
  }

  if (event.key === '?' || (event.shiftKey && event.key === '/')) {
    if (!table.state) return
    event.preventDefault()
    showShortcutsModal.value = !showShortcutsModal.value
    return
  }

  if (showShortcutsModal.value || !table.state) return

  const lower = event.key.toLowerCase()
  if (lower === 'm') {
    event.preventDefault()
    table.toggleMute()
    return
  }
  if (lower === 's') {
    event.preventDefault()
    table.toggleAutoSort()
    return
  }
  if (lower === 'e') {
    event.preventDefault()
    showReactions.value = !showReactions.value
    return
  }
  if (lower === 'v' && viewState.value?.my_role === 'dealer') {
    event.preventDefault()
    handleToggleDealerPov()
    return
  }

  if (event.key >= '1' && event.key <= '5') {
    if (actionBarRef.value?.canBet) {
      event.preventDefault()
      actionBarRef.value.selectQuickChipByIndex(Number(event.key) - 1)
    }
    return
  }

  if (lower === 'c') {
    if (actionBarRef.value?.canAct) {
      event.preventDefault()
      actionBarRef.value.triggerCall()
    }
    return
  }

  if (lower === 'f') {
    if (actionBarRef.value?.canAct) {
      event.preventDefault()
      actionBarRef.value.triggerFold()
    }
    return
  }

  if (event.key === 'Enter' || event.key === ' ') {
    if (target instanceof HTMLButtonElement || target instanceof HTMLAnchorElement) return
    if (table.isShowdownAnimating) {
      event.preventDefault()
      table.skipShowdown()
      return
    }
    if (table.state.phase === 'BETTING' && actionBarRef.value?.canBet) {
      event.preventDefault()
      actionBarRef.value.submitAnte()
      return
    }
    if (table.state.phase === 'WAITING') {
      if (table.state.my_role === 'dealer' && canDealerStart.value) {
        event.preventDefault()
        table.startRound()
        return
      }
      if (table.state.my_role === 'player') {
        event.preventDefault()
        table.toggleReady()
      }
    }
  }
}

onBeforeRouteLeave((to) => {
  if (allowRouteLeave.value) {
    allowRouteLeave.value = false
    return true
  }
  if (!isInActiveRound.value) {
    return true
  }
  openLeaveConfirm(to.fullPath)
  return false
})

watch(
  [() => table.state?.phase, () => auth.user?.chips],
  ([phase, chips]) => {
    const threshold = auth.reliefStatus?.threshold ?? 500
    if ((phase === 'WAITING' || !isInActiveRound.value) && typeof chips === 'number' && chips < threshold) {
      void auth.refreshReliefStatus()
    }
  }
)

onMounted(() => {
  window.addEventListener('beforeunload', handleBeforeUnload)
  window.addEventListener('click', handleGlobalClick)
  window.addEventListener('keydown', handleKeydown)
  void auth.refreshReliefStatus()
  void enterRoom(roomId.value)
})

watch(roomId, (newId, oldId) => {
  if (newId !== oldId) {
    void enterRoom(newId)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', handleBeforeUnload)
  window.removeEventListener('click', handleGlobalClick)
  window.removeEventListener('keydown', handleKeydown)
  clearPovTimers()
  if (announceTimer) window.clearTimeout(announceTimer)
  if (infoToastTimer) window.clearTimeout(infoToastTimer)
  if (inviteCopiedTimer) window.clearTimeout(inviteCopiedTimer)
})

onUnmounted(() => {
  table.disconnect()
})
</script>

<template>
  <div class="relative h-screen casino-bg flex flex-col overflow-hidden">
    <!-- Top Room Navbar -->
    <header class="relative z-30 glass-panel !border-x-0 !border-t-0 px-2 sm:px-4 h-14 flex items-center justify-between gap-2 shrink-0">
      <div class="flex items-center gap-1.5 sm:gap-2.5 flex-1 min-w-0 overflow-hidden">
        <button class="btn btn-ghost px-2 sm:px-3 py-1.5 rounded-lg text-xs font-semibold shrink-0 whitespace-nowrap" @click="handleBackToLobby">
          ← 大厅
        </button>
        <div class="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1 overflow-hidden">
          <span
            class="font-display font-bold text-gold-gradient text-xs sm:text-sm xl:text-base truncate min-w-0"
            :title="displayRoomName"
          >
            {{ displayRoomName }}
          </span>
          <span
            v-if="auth.isGuest"
            class="hidden lg:inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-cyan-500/20 border border-cyan-400/50 text-[10px] font-bold text-cyan-200 shrink-0"
            title="游客 AI 试玩沙盒：试玩筹码与战绩不带入正式服"
          >
            🧪 试玩沙盒
          </span>
          <span
            v-else-if="isRoomOwner"
            class="hidden xl:inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/50 text-[10px] font-bold text-amber-200 shrink-0"
            title="你是该房间房主，可随时修改房间配置或管理成员"
          >
            👑 房主
          </span>
          <span
            v-if="Number.isInteger(roomId) && roomId >= 1 && (hasResolvedRoomName || isPrivateRoom)"
            class="hidden sm:inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-400/15 border border-amber-400/35 text-[11px] font-mono font-bold text-amber-200 shrink-0"
          >
            <span v-if="isPrivateRoom" title="私密房间">🔒</span>
            <span>#{{ roomId }}</span>
          </span>
          <span
            v-if="table.state"
            class="hidden xl:inline-flex items-center gap-1.5 text-[11px] text-slate-300 font-mono bg-black/35 border border-white/10 px-2.5 py-0.5 rounded-full shrink-0"
            :title="`Ante ${table.state.rules.min_ante}~${table.state.rules.max_ante} | 上庄 ≥ ${table.state.rules.dealer_min_chips.toLocaleString()}${table.state.rules.max_loss_per_round != null ? ` | 单手封顶 ${table.state.rules.max_loss_per_round.toLocaleString()}` : ''} | 下注 ${table.state.rules.betting_timeout_seconds}s`"
          >
            <span class="text-amber-300/90">Ante {{ table.state.rules.min_ante }}~{{ table.state.rules.max_ante }}</span>
            <template v-if="table.state.rules.max_loss_per_round != null">
              <span class="text-slate-600">|</span>
              <span class="text-rose-300/90">封顶 {{ table.state.rules.max_loss_per_round.toLocaleString() }}</span>
            </template>
            <span class="hidden 2xl:inline text-slate-600">|</span>
            <span class="hidden 2xl:inline">上庄 ≥ {{ table.state.rules.dealer_min_chips.toLocaleString() }}</span>
            <span class="hidden 2xl:inline text-slate-600">|</span>
            <span class="hidden 2xl:inline text-sky-300/90">下注 {{ table.state.rules.betting_timeout_seconds }}s</span>
          </span>
        </div>
      </div>

      <div class="flex items-center gap-1 sm:gap-1.5 shrink-0">
        <!-- Room Owner Governance button (md+; on < md available inside More Menu) -->
        <button
          v-if="isRoomOwner && !auth.isGuest && table.state"
          class="hidden md:inline-flex btn px-2 xl:px-2.5 py-1 rounded-lg text-xs font-semibold items-center gap-1 bg-indigo-500/15 hover:bg-indigo-500/25 text-indigo-200 border border-indigo-400/45 transition-colors"
          title="房主管理：修改房间规则、密码、移出成员或解散房间"
          @click="openOwnerModal"
        >
          <span>⚙️</span>
          <span class="hidden xl:inline">管理</span>
        </button>

        <!-- Invite Share Modal button (md+; on < md available inside More Menu) -->
        <button
          v-if="!auth.isGuest && Number.isInteger(roomId) && roomId >= 1 && !loadRoomError"
          class="hidden md:inline-flex btn px-2 xl:px-2.5 py-1 rounded-lg text-xs font-semibold items-center gap-1 border bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border-amber-400/40 transition-colors"
          title="生成结构化邀请文案与直达链接"
          @click="openInviteModal"
        >
          <svg class="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="18" cy="5" r="3" />
            <circle cx="6" cy="12" r="3" />
            <circle cx="18" cy="19" r="3" />
            <line x1="8.59" y1="13.51" x2="15.42" y2="17.49" />
            <line x1="15.41" y1="6.51" x2="8.59" y2="10.49" />
          </svg>
          <span class="hidden xl:inline">邀请</span>
        </button>

        <!-- Mobile / Tablet drawer triggers (< lg) -->
        <button
          v-if="table.state"
          class="lg:hidden btn btn-ghost px-2 py-1 rounded-lg text-xs font-semibold flex items-center gap-1"
          title="数据与赔率"
          @click="mobileDrawer = 'left'"
        >
          <span>📊</span>
          <span class="hidden md:inline">赔率</span>
        </button>
        <button
          v-if="table.state"
          class="lg:hidden btn btn-ghost px-2 py-1 rounded-lg text-xs font-semibold flex items-center gap-1"
          title="战况与桌控"
          @click="mobileDrawer = 'right'"
        >
          <span>📡</span>
          <span class="hidden md:inline">战况</span>
        </button>

        <!-- Desktop sidebar collapse/expand toggles (lg+) -->
        <div v-if="table.state" class="hidden lg:flex items-center gap-0.5 bg-black/30 p-0.5 rounded-lg border border-white/10">
          <button
            class="px-2 py-1 rounded-md text-[11px] font-semibold transition-colors"
            :class="showLeftSidebar ? 'bg-amber-500/20 text-amber-200' : 'text-slate-400 hover:text-white'"
            title="展开/收起左侧数据与赔率栏"
            @click="showLeftSidebar = !showLeftSidebar"
          >
            ◧ 赔率栏
          </button>
          <button
            class="px-2 py-1 rounded-md text-[11px] font-semibold transition-colors"
            :class="showRightSidebar ? 'bg-amber-500/20 text-amber-200' : 'text-slate-400 hover:text-white'"
            title="展开/收起右侧战况与桌控栏"
            @click="showRightSidebar = !showRightSidebar"
          >
            战况栏 ◨
          </button>
        </div>

        <!-- Connection / Lock status -->
        <span
          v-if="needsPassword"
          class="hidden sm:flex items-center gap-1 text-[11px] px-2 py-1 rounded-full font-semibold border bg-amber-500/15 text-amber-200 border-amber-400/40"
        >
          <span>🔒</span>
          <span class="hidden xl:inline">需密码解锁</span>
        </span>
        <span
          v-else-if="!loadRoomError"
          class="hidden sm:flex items-center gap-1.5 text-[11px] px-2 py-1 rounded-full font-semibold border"
          :class="table.connected ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' : 'bg-rose-500/10 text-rose-300 border-rose-500/30'"
          :title="table.connected ? '实时同步中' : checkingAccess ? '校验中...' : '重连中...'"
        >
          <span class="relative flex w-2 h-2">
            <span
              class="absolute inline-flex w-full h-full rounded-full opacity-75 animate-ping"
              :class="table.connected ? 'bg-emerald-400' : 'bg-rose-400'"
            />
            <span class="relative inline-flex w-2 h-2 rounded-full" :class="table.connected ? 'bg-emerald-400' : 'bg-rose-400'" />
          </span>
          <span class="hidden 2xl:inline">{{ table.connected ? '实时同步' : checkingAccess ? '校验中...' : '重连中...' }}</span>
        </span>

        <!-- Dealer POV toggle (md+; on < md inside More Menu) -->
        <button
          v-if="viewState?.my_role === 'dealer'"
          class="hidden md:inline-flex btn btn-ghost px-2 py-1 rounded-lg text-xs font-semibold items-center gap-1"
          :class="table.dealerFirstPerson ? 'border-amber-400/60 text-amber-200 bg-amber-500/15' : ''"
          :title="
            table.dealerFirstPerson
              ? '当前：庄家第一视角（手牌在下方主座），点击切回经典俯视 (快捷键 V)'
              : '当前：经典俯视视角（庄家在上方），点击切换至庄家第一视角 (快捷键 V)'
          "
          @click="handleToggleDealerPov"
        >
          <span>{{ table.dealerFirstPerson ? '👑' : '👁️' }}</span>
          <span class="hidden 2xl:inline">{{ table.dealerFirstPerson ? '坐庄视角' : '经典视角' }}</span>
        </button>

        <!-- Showdown Pace toggle (lg+; on < lg inside More Menu) -->
        <button
          v-if="table.state"
          class="hidden lg:inline-flex btn btn-ghost px-2 py-1 rounded-lg text-xs font-semibold items-center gap-1"
          :class="table.showdownPace === 'fast' ? 'border-amber-400/50 text-amber-200' : ''"
          :title="table.showdownPace === 'fast' ? '当前：极速开牌（点击切换标准沉浸节奏）' : '当前：标准开牌（点击切换极速节奏）'"
          @click="table.toggleShowdownPace()"
        >
          <span>{{ table.showdownPace === 'fast' ? '⚡' : '🎬' }}</span>
          <span class="hidden 2xl:inline">{{ table.showdownPace === 'fast' ? '极速' : '标准' }}</span>
        </button>

        <!-- Sound volume popover (sm+; on < sm inside More Menu) -->
        <div class="hidden sm:flex relative items-center" @click.stop>
          <button
            class="btn btn-ghost px-2 py-1 rounded-lg text-xs flex items-center gap-1"
            :title="table.muted ? '开启音效 / 调节音量' : `当前音量 ${Math.round(table.volume * 100)}%（点击调节）`"
            @click="showVolumePopover = !showVolumePopover; showMoreMenu = false"
          >
            <span>{{ table.muted || table.volume <= 0 ? '🔇' : table.volume < 0.45 ? '🔉' : '🔊' }}</span>
            <span class="hidden 2xl:inline text-[11px] font-mono text-slate-300">
              {{ table.muted ? '0%' : `${Math.round(table.volume * 100)}%` }}
            </span>
          </button>
          <Transition name="fade">
            <div
              v-if="showVolumePopover"
              class="absolute right-0 top-full mt-2 w-52 rounded-2xl glass-panel border border-amber-400/35 p-3 shadow-2xl shadow-black/80 z-50 space-y-2.5"
            >
              <div class="flex items-center justify-between text-xs">
                <span class="font-bold text-amber-200">牌桌音效音量</span>
                <button
                  type="button"
                  class="px-2 py-0.5 rounded-md text-[11px] font-semibold border transition-colors"
                  :class="
                    table.muted
                      ? 'bg-rose-500/20 text-rose-200 border-rose-400/40'
                      : 'bg-emerald-500/15 text-emerald-200 border-emerald-400/40'
                  "
                  @click="table.toggleMute()"
                >
                  {{ table.muted ? '已静音' : '开启中' }}
                </button>
              </div>
              <div class="flex items-center gap-2">
                <input
                  type="range"
                  min="0"
                  max="100"
                  step="5"
                  :value="table.muted ? 0 : Math.round(table.volume * 100)"
                  aria-label="调节牌桌音量"
                  class="flex-1 h-1.5 accent-amber-400 cursor-pointer"
                  @input="handleHeaderVolumeInput"
                />
                <span class="w-9 text-right text-xs font-mono font-bold text-amber-300">
                  {{ table.muted ? 0 : Math.round(table.volume * 100) }}%
                </span>
              </div>
              <p class="text-[10px] text-slate-400 leading-snug">
                含最后 5 秒操作紧迫提醒音与防重播保护
              </p>
            </div>
          </Transition>
        </div>

        <button
          v-if="table.state"
          class="hidden lg:inline-flex btn btn-ghost px-2 py-1 rounded-lg text-xs items-center gap-1"
          title="键盘快捷键说明 (?)"
          @click="showShortcutsModal = true"
        >
          <span>⌨️</span>
        </button>

        <button
          v-if="table.state"
          class="hidden md:inline-flex btn px-2.5 py-1 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-xs text-amber-300 border border-amber-500/40 font-semibold whitespace-nowrap"
          @click="showPaytable = true"
        >
          赔率表
        </button>

        <!-- Compact Overflow Menu (< lg): houses owner management, invite, POV, pace, sound, paytable without ever colliding with header -->
        <div v-if="!loadRoomError" class="lg:hidden relative flex items-center" @click.stop>
          <button
            type="button"
            class="btn btn-ghost px-2 py-1 rounded-lg text-xs font-bold flex items-center justify-center"
            title="更多牌桌功能"
            aria-label="更多牌桌功能"
            @click="showMoreMenu = !showMoreMenu; showVolumePopover = false"
          >
            ⋯
          </button>
          <Transition name="fade">
            <div
              v-if="showMoreMenu"
              class="absolute right-0 top-full mt-2 w-48 rounded-2xl bg-[#091319] border border-amber-400/35 p-2 shadow-2xl shadow-black/90 z-50 space-y-1 text-xs"
            >
              <div
                v-if="!needsPassword"
                class="flex items-center justify-between px-2.5 py-1.5 rounded-xl bg-black/40 border border-white/5 text-[11px]"
              >
                <span class="text-slate-400">连接状态</span>
                <span :class="table.connected ? 'text-emerald-300 font-semibold' : 'text-rose-300 font-semibold'">
                  ● {{ table.connected ? '实时同步' : checkingAccess ? '校验中...' : '重连中...' }}
                </span>
              </div>
              <button
                v-if="isRoomOwner && !auth.isGuest && table.state"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-indigo-500/15 text-indigo-200 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; openOwnerModal()"
              >
                <span>⚙️</span><span>房主管理</span>
              </button>
              <button
                v-if="!auth.isGuest && Number.isInteger(roomId) && roomId >= 1"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-amber-500/15 text-amber-200 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; openInviteModal()"
              >
                <span>🔗</span><span>分享邀请</span>
              </button>
              <button
                v-if="viewState?.my_role === 'dealer'"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-white/10 text-amber-100 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; handleToggleDealerPov()"
              >
                <span>{{ table.dealerFirstPerson ? '👁️' : '👑' }}</span>
                <span>{{ table.dealerFirstPerson ? '切回经典视角' : '切换坐庄视角' }}</span>
              </button>
              <button
                v-if="table.state"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-white/10 text-slate-200 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; table.toggleShowdownPace()"
              >
                <span>{{ table.showdownPace === 'fast' ? '🎬' : '⚡' }}</span>
                <span>{{ table.showdownPace === 'fast' ? '切换标准开牌' : '切换极速开牌' }}</span>
              </button>
              <button
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-white/10 text-slate-200 font-semibold flex items-center gap-2"
                @click="table.toggleMute()"
              >
                <span>{{ table.muted || table.volume <= 0 ? '🔇' : '🔊' }}</span>
                <span>{{ table.muted || table.volume <= 0 ? '音效：已静音' : `音效：${Math.round(table.volume * 100)}%` }}</span>
              </button>
              <button
                v-if="table.state"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-amber-500/15 text-amber-300 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; showPaytable = true"
              >
                <span>📖</span><span>规则与赔率表</span>
              </button>
              <button
                v-if="table.state"
                type="button"
                class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-white/10 text-slate-300 font-semibold flex items-center gap-2"
                @click="showMoreMenu = false; showShortcutsModal = true"
              >
                <span>⌨️</span><span>快捷键说明</span>
              </button>
            </div>
          </Transition>
        </div>

        <div class="flex items-center gap-1 text-[11px] sm:text-xs font-mono font-bold text-amber-300 bg-black/45 px-2 sm:px-2.5 py-1 rounded-lg border border-amber-400/30 shadow-inner shrink-0">
          <span>🪙</span>
          <AnimatedNumber :value="auth.user?.chips ?? 0" />
        </div>
      </div>
    </header>

    <!-- Floating Error Toast -->
    <Transition name="toast">
      <div
        v-if="table.errorToast"
        class="fixed top-16 left-1/2 -translate-x-1/2 z-50 px-5 py-2.5 rounded-xl bg-gradient-to-r from-rose-600 to-rose-500 border border-rose-300/40 text-white text-sm font-bold shadow-2xl shadow-rose-900/50 flex items-center gap-2"
      >
        <span>⚠️</span>{{ table.errorToast }}
      </div>
    </Transition>

    <!-- Floating Info Toast -->
    <Transition name="toast">
      <div
        v-if="infoToast && !table.errorToast"
        class="fixed top-16 left-1/2 -translate-x-1/2 z-50 px-5 py-2.5 rounded-xl bg-gradient-to-r from-emerald-950/95 via-slate-900/95 to-emerald-950/95 border border-amber-400/50 text-amber-100 text-sm font-semibold shadow-2xl shadow-black/70 backdrop-blur flex items-center gap-2"
      >
        <span class="text-emerald-300">✦</span>{{ infoToast }}
      </div>
    </Transition>

    <!-- Three-Column Desktop Workspace (Left Panel + Center Felt Stage + Right Panel) -->
    <div v-if="viewState" class="relative flex-1 min-h-0 flex overflow-hidden">
      <!-- Left Sidebar (lg/xl permanent, collapsible) -->
      <div
        v-if="showLeftSidebar"
        class="hidden lg:block w-[248px] xl:w-[290px] 2xl:w-[320px] shrink-0 h-full overflow-hidden z-10"
      >
        <TableLeftPanel
          :state="viewState"
          :my-player-seat="table.myPlayerSeat"
          :total-table-pot="table.totalTablePot"
          :occupied-player-count="table.occupiedPlayerCount"
          :session-rounds="table.sessionRounds"
          :session-net-profit="table.sessionNetProfit"
          :session-wins="table.sessionWins"
          :session-win-rate="table.sessionWinRate"
          :last-settlement="table.lastSettlementSnapshot"
          :my-user-id="auth.user?.id ?? null"
          @open-paytable="showPaytable = true"
        />
      </div>

      <!-- Center Main Poker Table Stage -->
      <main
        ref="stageMainRef"
        class="table-stage relative flex-1 min-w-0 felt-table p-3 sm:p-5 xl:p-6 flex flex-col overflow-y-auto overflow-x-hidden thin-scrollbar"
        :class="isDealerPov ? 'dealer-pov' : ''"
      >
        <!-- Oval mahogany + gold rail & felt markings -->
        <div class="table-oval hidden md:block" />
        <!-- Subtle golden light sweep during POV camera switch -->
        <div
          v-if="povFlipping"
          class="pointer-events-none absolute inset-x-0 top-0 h-1/2 z-10 bg-gradient-to-b from-amber-300/15 via-amber-200/5 to-transparent pov-light-sweep"
          aria-hidden="true"
        />
        <div class="table-watermark hidden md:flex flex-col items-center gap-1.5">
          <span class="text-4xl xl:text-6xl">CARIBBEAN · STUD</span>
          <span class="text-[10px] xl:text-xs tracking-[0.45em] text-amber-200/20 font-sans font-semibold">
            {{ isDealerPov ? 'DEALER FIRST-PERSON POV · HOUSE BANK CONTROLS' : 'DEALER QUALIFIES WITH A-K OR BETTER · ANTE PAYS 1:1' }}
          </span>
        </div>

        <div
          class="relative max-w-5xl w-full mx-auto flex flex-col gap-3.5 sm:gap-4 sm:my-auto pt-4 pb-2 sm:py-3"
          :class="povFlipping ? 'stage-pov-flip' : ''"
        >
          <!-- Dealer Seat Zone (on mobile < sm always visible first so MY BANK stays above the fold; on sm+ glides to bottom in Dealer POV) -->
          <div ref="dealerZoneRef" class="w-full" :class="isDealerPov ? 'order-1 sm:order-3' : 'order-1'">
            <DealerSeat
              :dealer="viewState.dealer"
              :dealer-min-chips="viewState.rules.dealer_min_chips"
              :my-role="viewState.my_role"
              :phase="viewState.phase"
              :can-start="canDealerStart"
              :settlement="table.state?.last_settlement ?? null"
              :showdown-state="table.showdown"
              :auto-sort="table.autoSort"
              :pending-action="table.pendingAction"
              :reaction="table.seatReactions['dealer'] ?? null"
              :pov-mode="isDealerPov ? 'dealer-bottom' : 'classic'"
              :controls-in-action-bar="viewState.my_role === 'dealer'"
              @sit-dealer="table.sitDealer()"
              @leave-seat="table.leaveSeat()"
              @start-round="table.startRound()"
              @summon-bot-dealer="table.summonBotDealer()"
              @dismiss-bot-dealer="table.dismissBotDealer()"
            />
          </div>

          <!-- Center Status & Live Pot Strip / Non-blocking Settlement Banner -->
          <div class="order-2 relative flex flex-col items-center justify-center py-1 min-h-[76px]">
            <Transition name="result-banner" mode="out-in">
              <WinOverlay
                v-if="table.roundResult"
                :key="`res-${table.roundResult.id}`"
                :result="table.roundResult"
                :countdown-seconds="table.remainingSeconds"
                @close="table.dismissResult()"
              />
              <div v-else key="status-strip" class="flex flex-col items-center gap-2">
                <div class="flex flex-wrap items-center justify-center gap-2.5 sm:gap-3">
                  <Transition name="swap" mode="out-in">
                    <span
                      :key="`${viewState.phase}-${table.showdown.stage}`"
                      class="flex items-center gap-1.5 px-4 py-1.5 rounded-full text-xs sm:text-sm font-bold border backdrop-blur"
                      :class="phaseBadge.cls"
                    >
                      <span>{{ phaseBadge.icon }}</span>{{ phaseBadge.text }}
                    </span>
                  </Transition>

                  <!-- Live Chip Flow Callout during Collect / Payout (direction & color adapt to Dealer POV) -->
                  <Transition name="swap" mode="out-in">
                    <div
                      v-if="table.isShowdownAnimating && table.showdown.chipFlow"
                      :key="`flow-${table.showdown.chipFlow.key}`"
                      class="flex items-center gap-2 px-3.5 py-1.5 rounded-full border backdrop-blur text-xs font-bold"
                      :class="[
                        chipFlowPointsDown ? 'chip-flow-down' : 'chip-flow-up',
                        table.showdown.chipFlow.direction === 'to-dealer'
                          ? isDealerPov
                            ? 'bg-emerald-950/85 border-emerald-400/70 text-emerald-100 shadow-[0_0_24px_rgba(52,211,153,0.36)]'
                            : 'bg-rose-950/80 border-rose-400/60 text-rose-100 shadow-[0_0_20px_rgba(244,63,94,0.28)]'
                          : table.showdown.chipFlow.tier === 'mega'
                            ? 'bg-amber-900/90 border-amber-300 text-amber-100 shadow-[0_0_28px_rgba(251,191,36,0.5)]'
                            : isDealerPov
                              ? 'bg-rose-950/80 border-rose-400/60 text-rose-100 shadow-[0_0_20px_rgba(244,63,94,0.28)]'
                              : 'bg-emerald-950/85 border-emerald-400/60 text-emerald-100 shadow-[0_0_22px_rgba(52,211,153,0.3)]',
                      ]"
                    >
                      <span>{{ chipFlowPointsDown ? '⬇️' : '⬆️' }}</span>
                      <span>{{ table.showdown.chipFlow.label }}</span>
                      <span class="font-mono font-black text-amber-300">
                        +{{ table.showdown.chipFlow.amount.toLocaleString() }}
                      </span>
                    </div>
                    <!-- Live Table Pot Badge -->
                    <div
                      v-else-if="table.totalTablePot > 0"
                      key="pot-badge"
                      class="flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-black/45 border border-amber-400/45 shadow-[0_0_24px_rgba(251,191,36,0.18)] backdrop-blur"
                    >
                      <span class="casino-chip chip-c5 w-5 h-5 text-[9px]" />
                      <span class="text-[11px] text-amber-200/80 font-semibold">本局总底池</span>
                      <span class="font-mono font-black text-sm text-amber-300">
                        <AnimatedNumber :value="table.totalTablePot" />
                      </span>
                    </div>
                  </Transition>

                  <Transition name="fade">
                    <CountdownRing v-if="table.remainingSeconds > 0" :remaining="table.remainingSeconds" :total="countdownTotal" />
                  </Transition>

                  <!-- Skip choreography escape hatch -->
                  <button
                    v-if="table.isShowdownAnimating"
                    type="button"
                    class="btn px-2.5 py-1 rounded-full bg-slate-900/80 hover:bg-slate-800 border border-white/20 text-[11px] font-bold text-slate-200 hover:text-amber-200 backdrop-blur"
                    title="立即展示本局最终结算结果"
                    @click="table.skipShowdown()"
                  >
                    ⏭ 跳过动画
                  </button>
                </div>

                <Transition name="swap" mode="out-in">
                  <p
                    :key="viewState.notice"
                    class="text-xs sm:text-sm text-emerald-50/95 font-medium text-center px-4 py-1 rounded-full bg-black/25 border border-white/5 [text-shadow:0_1px_2px_rgba(0,0,0,0.65)]"
                  >
                    {{ viewState.notice }}
                  </p>
                </Transition>
              </div>
            </Transition>
          </div>

          <!-- Player Seats Zone (order-3 on mobile and in Classic POV; sm:order-1 opponent row at top in Dealer POV) -->
          <div ref="playersZoneRef" class="w-full" :class="isDealerPov ? 'order-3 sm:order-1' : 'order-3'">
            <TransitionGroup tag="div" name="list" class="grid gap-3.5 sm:gap-4" :class="seatsGridClass">
              <PlayerSeat
                v-for="(seatNo, i) in visibleSeatNos"
                :key="seatNo"
                :style="{ '--i': i }"
                :seat-no="seatNo"
                :seat="viewState.players[seatNo - 1] ?? null"
                :is-self="viewState.my_role === 'player' && viewState.my_seat_no === seatNo"
                :can-sit="viewState.my_role === null"
                :phase="viewState.phase"
                :settlement-info="settlementForSeat(seatNo)"
                :spotlit="table.isShowdownAnimating && table.showdown.activeSeatNo === seatNo"
                :card-size="playerCardSize"
                :auto-sort="table.autoSort"
                :pending-action="table.pendingAction"
                :reaction="table.seatReactions[`seat:${seatNo}`] ?? null"
                :opponent-top="isDealerPov"
                @sit-player="table.sitPlayer"
                @add-bot-player="table.addBotPlayer"
                @remove-bot-player="table.removeBotPlayer"
              />
            </TransitionGroup>
          </div>
        </div>

        <!-- Floating Spectator Reaction Pill -->
        <Transition name="fade">
          <div
            v-if="table.seatReactions['spectator']"
            class="pointer-events-none fixed bottom-28 left-1/2 -translate-x-1/2 z-30 px-3.5 py-1.5 rounded-full bg-slate-950/90 border border-amber-400/50 shadow-xl shadow-black/60 text-xs font-bold text-amber-100 flex items-center gap-1.5 backdrop-blur"
          >
            <span class="text-slate-400 font-semibold">👁️ {{ table.seatReactions['spectator'].nickname }}</span>
            <span class="text-base leading-none">{{ table.seatReactions['spectator'].emoji }}</span>
            <span>{{ table.seatReactions['spectator'].text }}</span>
          </div>
        </Transition>

        <!-- Phase announcement banner (mode="out-in" prevents overlapping banners; lifted slightly in Dealer POV so it never covers MY BANK badge) -->
        <div
          class="pointer-events-none fixed inset-0 z-40 flex items-center justify-center"
          :class="isDealerPov ? 'pb-28 sm:pb-24' : ''"
        >
          <Transition name="banner" mode="out-in">
            <div v-if="announce" :key="announce.key" class="flex flex-col items-center">
              <div class="absolute w-[120vw] h-28 bg-gradient-to-r from-transparent via-black/60 to-transparent" />
              <div
                class="relative font-display font-black text-5xl sm:text-7xl bg-gradient-to-b bg-clip-text text-transparent drop-shadow-[0_4px_0_rgba(0,0,0,0.5)]"
                :class="announce.cls"
              >
                {{ announce.title }}
              </div>
              <div class="relative mt-1 text-xs sm:text-sm font-bold tracking-[0.6em] text-white/80">{{ announce.sub }}</div>
            </div>
          </Transition>
        </div>
      </main>

      <!-- Right Sidebar (lg/xl permanent, collapsible) -->
      <div
        v-if="showRightSidebar"
        class="hidden lg:block w-[256px] xl:w-[300px] 2xl:w-[330px] shrink-0 h-full overflow-hidden z-10"
      >
        <TableRightPanel
          :state="viewState"
          :my-player-seat="table.myPlayerSeat"
          :my-user-id="auth.user?.id ?? null"
          :first-empty-seat-no="firstEmptySeatNo"
          :bumpable-bot-seat-no="bumpableBotSeatNo"
          :bot-player-seat-nos="table.botPlayerSeatNos"
          :muted="table.muted"
          :volume="table.volume"
          :pending-action="table.pendingAction"
          :event-logs="table.eventLogs"
          :last-settlement="table.lastSettlementSnapshot"
          :last-settlement-round-seq="table.lastSettlementRoundSeq"
          :seat-nicknames="table.seatNicknames"
          :dealer-nickname="table.dealerNicknameSnapshot"
          @sit-dealer="table.sitDealer()"
          @sit-player="table.sitPlayer"
          @toggle-ready="table.toggleReady()"
          @summon-bot-dealer="table.summonBotDealer()"
          @dismiss-bot-dealer="table.dismissBotDealer()"
          @add-bot-player="table.addBotPlayer"
          @dismiss-all-bots="table.dismissAllBotPlayers()"
          @toggle-mute="table.toggleMute()"
          @update-volume="(v) => table.setVolume(v, { preview: true })"
          @open-paytable="showPaytable = true"
          @clear-logs="table.clearEventLogs()"
        />
      </div>

      <!-- Mobile / Tablet Slide-over Drawers (< lg, opaque shell prevents table text bleed-through) -->
      <Transition name="fade">
        <div
          v-if="mobileDrawer"
          class="lg:hidden fixed inset-0 z-40 bg-black/80 backdrop-blur-md flex"
          :class="mobileDrawer === 'right' ? 'justify-end' : 'justify-start'"
          @click.self="mobileDrawer = null"
        >
          <div
            class="relative w-[min(340px,88vw)] h-full bg-[#071015] shadow-2xl flex flex-col"
            :class="mobileDrawer === 'right' ? 'border-l border-amber-400/25' : 'border-r border-amber-400/25'"
          >
            <div class="flex items-center justify-between px-4 py-2.5 bg-[#050c10] border-b border-amber-400/20">
              <span class="text-xs font-extrabold text-amber-200 tracking-wider">
                {{ mobileDrawer === 'left' ? '📊 牌桌数据与赔率速查' : '📡 实时战况与快捷桌控' }}
              </span>
              <button
                class="w-7 h-7 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
                @click="mobileDrawer = null"
              >
                ✕
              </button>
            </div>
            <div class="flex-1 min-h-0 overflow-hidden bg-[#071015]">
              <TableLeftPanel
                v-if="mobileDrawer === 'left'"
                :state="viewState"
                :my-player-seat="table.myPlayerSeat"
                :total-table-pot="table.totalTablePot"
                :occupied-player-count="table.occupiedPlayerCount"
                :session-rounds="table.sessionRounds"
                :session-net-profit="table.sessionNetProfit"
                :session-wins="table.sessionWins"
                :session-win-rate="table.sessionWinRate"
                :last-settlement="table.lastSettlementSnapshot"
                :my-user-id="auth.user?.id ?? null"
                @open-paytable="mobileDrawer = null; showPaytable = true"
              />
              <TableRightPanel
                v-else
                :state="viewState"
                :my-player-seat="table.myPlayerSeat"
                :my-user-id="auth.user?.id ?? null"
                :first-empty-seat-no="firstEmptySeatNo"
                :bumpable-bot-seat-no="bumpableBotSeatNo"
                :bot-player-seat-nos="table.botPlayerSeatNos"
                :muted="table.muted"
                :volume="table.volume"
                :pending-action="table.pendingAction"
                :event-logs="table.eventLogs"
                :last-settlement="table.lastSettlementSnapshot"
                :last-settlement-round-seq="table.lastSettlementRoundSeq"
                :seat-nicknames="table.seatNicknames"
                :dealer-nickname="table.dealerNicknameSnapshot"
                @sit-dealer="table.sitDealer()"
                @sit-player="table.sitPlayer"
                @toggle-ready="table.toggleReady()"
                @summon-bot-dealer="table.summonBotDealer()"
                @dismiss-bot-dealer="table.dismissBotDealer()"
                @add-bot-player="table.addBotPlayer"
                @dismiss-all-bots="table.dismissAllBotPlayers()"
                @toggle-mute="table.toggleMute()"
                @update-volume="(v) => table.setVolume(v, { preview: true })"
                @open-paytable="mobileDrawer = null; showPaytable = true"
                @clear-logs="table.clearEventLogs()"
              />
            </div>
          </div>
        </div>
      </Transition>
    </div>

    <!-- Room Load Error State -->
    <div v-else-if="loadRoomError" class="relative flex-1 flex items-center justify-center p-4 overflow-hidden">
      <FloatingSuits :count="12" />
      <div class="relative z-10 glass-panel gold-border rounded-3xl max-w-md w-full p-7 text-center space-y-4 animate-fade-up">
        <div class="mx-auto w-14 h-14 rounded-2xl bg-rose-500/15 border border-rose-400/40 flex items-center justify-center text-2xl">
          🚪
        </div>
        <h2 class="text-xl font-display font-black text-white">无法进入牌桌</h2>
        <p class="text-sm text-rose-200/90">{{ loadRoomError }}</p>
        <div class="flex items-center justify-center gap-3 pt-2">
          <button class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold" @click="enterRoom(roomId)">
            ↻ 重试
          </button>
          <button class="btn btn-gold px-5 py-2 rounded-xl text-xs font-black" @click="router.push({ name: 'lobby' })">
            返回牌桌大厅
          </button>
        </div>
      </div>
    </div>

    <!-- Private Room Password Unlock Gate -->
    <div v-else-if="needsPassword" class="relative flex-1 flex items-center justify-center p-4 overflow-y-auto">
      <FloatingSuits :count="16" />
      <div
        class="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[520px] h-[520px] rounded-full bg-[radial-gradient(circle,rgba(251,191,36,0.13)_0%,rgba(16,185,129,0.09)_45%,transparent_72%)] blur-2xl"
        aria-hidden="true"
      />

      <div class="relative z-10 glass-panel gold-border rounded-3xl max-w-md w-full p-7 sm:p-8 shadow-[0_25px_70px_rgba(0,0,0,0.75)] animate-fade-up">
        <!-- Badge -->
        <div class="flex justify-center mb-3">
          <span class="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-amber-400/15 border border-amber-400/40 text-[11px] font-bold tracking-[0.2em] text-amber-200">
            <span>🔒</span> PRIVATE VIP TABLE · 私密房间
          </span>
        </div>

        <!-- Room Name & #ID -->
        <div class="text-center mb-5">
          <div class="flex items-center justify-center gap-2 flex-wrap">
            <h2 class="text-2xl font-display font-black text-gold-gradient break-all">
              {{ roomMeta?.name || `房间 #${roomId}` }}
            </h2>
            <span
              v-if="roomMeta?.name"
              class="px-2.5 py-0.5 rounded-full bg-amber-400/15 border border-amber-400/40 text-xs font-mono font-bold text-amber-200"
            >
              #{{ roomMeta.id }}
            </span>
          </div>
          <p class="text-xs text-slate-400 mt-2">请输入房间密码解锁，解锁后可自由观战或快速入座</p>
        </div>

        <!-- Room Live Summary -->
        <div
          v-if="roomMeta"
          class="grid grid-cols-3 gap-2 mb-5 p-3 rounded-2xl bg-black/35 border border-white/10 text-center"
        >
          <div class="px-1">
            <p class="text-[10px] text-slate-400">底注范围</p>
            <p class="text-xs sm:text-sm font-mono font-bold text-amber-200 mt-0.5">
              {{ roomMeta.min_ante }}~{{ roomMeta.max_ante }}
            </p>
          </div>
          <div class="px-1 border-x border-white/10">
            <p class="text-[10px] text-slate-400">当前在座</p>
            <p class="text-xs sm:text-sm font-mono font-bold text-emerald-300 mt-0.5">
              {{ seatedCountMeta }} / {{ roomMeta.max_players + 1 }} 人
            </p>
          </div>
          <div class="px-1">
            <p class="text-[10px] text-slate-400">空闲闲家位</p>
            <p class="text-xs sm:text-sm font-mono font-bold text-sky-300 mt-0.5">
              {{ Math.max(roomMeta.max_players - roomMeta.player_count, 0) }} / {{ roomMeta.max_players }}
            </p>
          </div>
        </div>

        <!-- Unlock Form -->
        <form class="space-y-4" @submit.prevent="handleUnlock('spectate')">
          <div>
            <label class="block text-xs font-semibold text-slate-300 mb-1.5">房间密码</label>
            <div class="relative">
              <input
                v-model="unlockPassword"
                :type="showUnlockPassword ? 'text' : 'password'"
                required
                maxlength="32"
                autocomplete="off"
                placeholder="请输入房间口令"
                class="input-field pl-3.5 pr-11 py-2.5 font-mono tracking-wider"
                @input="unlockError = ''; unlockRateLimited = false"
              />
              <button
                type="button"
                class="absolute right-2.5 top-1/2 -translate-y-1/2 px-1.5 py-1 text-xs text-slate-400 hover:text-amber-200 transition-colors"
                :title="showUnlockPassword ? '隐藏密码' : '显示密码'"
                @click="showUnlockPassword = !showUnlockPassword"
              >
                {{ showUnlockPassword ? '🙈' : '👁️' }}
              </button>
            </div>
          </div>

          <div
            v-if="unlockError"
            :key="unlockErrorKey"
            class="text-xs rounded-xl px-3.5 py-2.5 animate-shake border flex items-start gap-2"
            :class="
              unlockRateLimited
                ? 'text-amber-200 bg-amber-950/60 border-amber-500/60'
                : 'text-rose-200 bg-rose-950/60 border-rose-600/60'
            "
          >
            <span class="shrink-0">{{ unlockRateLimited ? '⏳' : '⚠️' }}</span>
            <span>{{ unlockError }}</span>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-1">
            <button
              type="submit"
              :disabled="unlocking"
              class="btn btn-ghost py-2.5 px-4 rounded-xl font-bold text-xs sm:text-sm disabled:opacity-60 border border-amber-400/35 hover:border-amber-300/70"
            >
              <span v-if="unlocking && unlockAction === 'spectate'" class="inline-flex items-center gap-1.5">
                <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                验证中...
              </span>
              <span v-else>👁️ 解锁并观战</span>
            </button>

            <button
              type="button"
              :disabled="unlocking"
              class="btn btn-gold py-2.5 px-4 rounded-xl font-black text-xs sm:text-sm disabled:opacity-60"
              @click="handleUnlock('sit')"
            >
              <span v-if="unlocking && unlockAction === 'sit'" class="inline-flex items-center gap-1.5">
                <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                入座中...
              </span>
              <span v-else>🪑 解锁并快速入座</span>
            </button>
          </div>
        </form>

        <div class="mt-5 pt-4 border-t border-white/10 flex items-center justify-between text-xs text-slate-400">
          <button
            type="button"
            class="hover:text-amber-200 transition-colors font-semibold"
            @click="router.push({ name: 'lobby' })"
          >
            ← 返回牌桌大厅
          </button>
          <span class="text-[11px] text-slate-500">密码仅用于本次会话通行证</span>
        </div>
      </div>
    </div>

    <!-- Loading state before room_state arrives -->
    <div v-else class="flex-1 flex flex-col items-center justify-center gap-5 text-slate-300 text-sm">
      <div class="relative w-24 h-20">
        <span
          v-for="i in 3"
          :key="i"
          class="absolute left-1/2 top-0 w-12 h-16 -ml-6 rounded-lg border-2 border-amber-300/80 bg-gradient-to-br from-red-800 to-red-950 shadow-xl animate-float"
          :style="{ '--r': `${(i - 2) * 16}deg`, animationDelay: `${i * 0.25}s`, animationDuration: '1.8s' }"
        />
      </div>
      <span class="animate-pulse tracking-widest">{{ checkingAccess ? '正在校验房间权限…' : '正在连接牌桌服务器…' }}</span>
    </div>

    <!-- Pinned Bottom Action Bar -->
    <ActionBar
      v-if="table.state"
      ref="actionBarRef"
      :phase="table.state.phase"
      :my-role="table.state.my_role"
      :my-seat="table.myPlayerSeat"
      :my-hand-hint="table.state.my_hand_hint"
      :rules="table.state.rules"
      :first-empty-seat-no="firstEmptySeatNo"
      :bumpable-bot-seat-no="bumpableBotSeatNo"
      :auto-sort="table.autoSort"
      :pending-action="table.pendingAction"
      :show-relief-button="showRoomReliefButton"
      :relief-amount="auth.reliefStatus?.grant_amount ?? 2000"
      :relief-remaining="auth.reliefStatus?.remaining_today ?? 0"
      :claiming-relief="auth.claimingRelief"
      :reactions="table.state.rules.reactions ?? []"
      :reaction-cooldown="table.reactionCooldown"
      :show-reactions="showReactions"
      :dealer="viewState?.dealer ?? table.state.dealer"
      :can-dealer-start="canDealerStart"
      :dealer-summary="dealerConsoleSummary"
      :dealer-risk="dealerRiskMetrics"
      :show-dealer-risk="showDealerRiskPopover"
      :is-showdown-animating="table.isShowdownAnimating"
      :showdown-dealer-text="showdownDealerText"
      @place-ante="table.placeAnte"
      @player-action="table.playerAction"
      @leave-seat="table.leaveSeat()"
      @toggle-ready="table.toggleReady()"
      @sit-player="table.sitPlayer"
      @toggle-auto-sort="table.toggleAutoSort()"
      @claim-relief="handleClaimRelief"
      @send-reaction="handleSendReaction"
      @toggle-reactions="showReactions = !showReactions; showDealerRiskPopover = false"
      @toggle-dealer-risk="showDealerRiskPopover = !showDealerRiskPopover; showReactions = false"
      @start-round="table.startRound()"
      @skip-showdown="table.skipShowdown()"
    />

    <!-- Paytable Modal -->
    <PaytableModal
      v-if="table.state"
      :open="showPaytable"
      :rules="table.state.rules"
      @close="showPaytable = false"
    />

    <!-- Mid-Round Leave Confirmation Modal -->
    <Transition name="modal">
      <div
        v-if="showLeaveConfirm"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="cancelLeaveRoom"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6 space-y-4">
          <div class="flex items-start gap-3">
            <div class="w-10 h-10 rounded-xl bg-amber-500/20 border border-amber-400/40 flex items-center justify-center text-xl shrink-0">
              ⚠️
            </div>
            <div class="min-w-0">
              <h3 class="text-base font-display font-black text-gold-gradient">确认中途离开牌局？</h3>
              <p class="mt-1 text-xs text-slate-300 leading-relaxed">
                <template v-if="table.state?.my_role === 'dealer'">
                  你当前正在坐庄，本局仍在结算流程中。离开页面不会中断本局结算，系统仍将按规则完成本局赔付。
                </template>
                <template v-else>
                  你已在本局押下底注且尚未结算。此时离开将无法退还已下注底注，若未完成决策还会触发超时自动弃牌。
                </template>
              </p>
            </div>
          </div>

          <div
            class="rounded-2xl px-3.5 py-3 text-xs leading-relaxed border"
            :class="
              table.state?.my_role === 'dealer'
                ? 'bg-amber-500/10 border-amber-400/30 text-amber-100'
                : 'bg-rose-500/10 border-rose-400/30 text-rose-100'
            "
          >
            <template v-if="table.state?.my_role === 'dealer'">
              若想在本局结束后自动离座，建议选择「改为预约下庄」，留在本桌查看最终结算结果。
            </template>
            <template v-else>
              建议留在当前牌局完成决策与结算；如需下局离座，可点击底部「本局后离座」。
            </template>
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
            <button
              type="button"
              class="btn btn-gold px-4 py-2 rounded-xl text-xs font-extrabold"
              @click="cancelLeaveRoom"
            >
              留在本局
            </button>
            <button
              v-if="canScheduleDealerLeave"
              type="button"
              class="btn btn-ghost !border-amber-400/45 !text-amber-200 px-3.5 py-2 rounded-xl text-xs font-semibold"
              @click="scheduleDealerLeaveAndStay"
            >
              改为预约下庄
            </button>
            <button
              type="button"
              class="btn btn-danger-ghost px-3.5 py-2 rounded-xl text-xs font-semibold"
              @click="confirmLeaveRoom"
            >
              确认离开
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Cross-Room Seat Conflict Modal -->
    <Transition name="modal">
      <div
        v-if="table.otherRoomSeatConflict"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="!table.transferringSeat && table.dismissOtherRoomSeatConflict()"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6 space-y-4">
          <div class="flex items-start gap-3">
            <div class="w-10 h-10 rounded-xl bg-amber-500/20 border border-amber-400/40 flex items-center justify-center text-xl shrink-0">
              💺
            </div>
            <div class="min-w-0">
              <h3 class="text-base font-display font-black text-gold-gradient">已在其他房间入座</h3>
              <p class="mt-1 text-xs text-slate-300 leading-relaxed">
                你当前已在
                <span class="font-semibold text-amber-300">
                  房间 #{{ table.otherRoomSeatConflict.otherRoomId }}「{{ table.otherRoomSeatConflict.otherRoomName }}」
                </span>
                入座。
              </p>
            </div>
          </div>

          <div
            v-if="table.otherRoomSeatConflict.canForceLeave"
            class="rounded-2xl bg-emerald-500/10 border border-emerald-400/25 px-3.5 py-3 text-xs text-emerald-100 leading-relaxed"
          >
            原房间当前未参与进行中的下注结算，可直接从原房间离座并
            <span class="font-bold text-amber-200">
              {{
                table.otherRoomSeatConflict.targetAction === 'sit_dealer'
                  ? '抢庄入座本房间'
                  : `入座本房间 ${table.otherRoomSeatConflict.targetSeatNo} 号位`
              }}
            </span>
            。
          </div>

          <div
            v-else
            class="rounded-2xl bg-rose-500/10 border border-rose-400/30 px-3.5 py-3 text-xs text-rose-200 leading-relaxed"
          >
            你在原房间正有进行中的牌局，需等待本局结算后才能换房，请先返回原房间完成本局。
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
            <button
              type="button"
              class="btn btn-ghost px-3.5 py-2 rounded-xl text-xs font-semibold"
              :disabled="table.transferringSeat"
              @click="table.dismissOtherRoomSeatConflict()"
            >
              {{ table.otherRoomSeatConflict.canForceLeave ? '取消' : '知道了' }}
            </button>
            <button
              type="button"
              class="btn btn-ghost !border-amber-400/40 !text-amber-200 px-3.5 py-2 rounded-xl text-xs font-semibold"
              :disabled="table.transferringSeat"
              @click="
                () => {
                  const rid = table.otherRoomSeatConflict?.otherRoomId
                  table.dismissOtherRoomSeatConflict()
                  if (rid) router.push({ name: 'room', params: { id: rid } })
                }
              "
            >
              前往房间 #{{ table.otherRoomSeatConflict.otherRoomId }}
            </button>
            <button
              v-if="table.otherRoomSeatConflict.canForceLeave"
              type="button"
              class="btn btn-gold px-4 py-2 rounded-xl text-xs font-extrabold"
              :disabled="table.transferringSeat"
              @click="table.confirmTransferSeat()"
            >
              {{ table.transferringSeat ? '换座中…' : '离座并入座' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Structured Invite Share Modal -->
    <Transition name="modal">
      <div
        v-if="showInviteModal"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="showInviteModal = false"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-lg w-full p-6 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 class="text-lg font-display font-black text-gold-gradient">📤 分享房间邀请</h3>
              <p class="text-xs text-slate-400 mt-0.5">一键复制结构化约局文案，或单独复制直达链接</p>
            </div>
            <button
              type="button"
              class="w-8 h-8 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              @click="showInviteModal = false"
            >
              ✕
            </button>
          </div>

          <div
            v-if="isPrivateRoom && isRoomOwner"
            class="rounded-2xl bg-amber-500/10 border border-amber-400/30 p-3 space-y-2"
          >
            <label class="flex items-center gap-2 text-xs font-semibold text-amber-200 cursor-pointer select-none">
              <input
                v-model="includePwdInShare"
                type="checkbox"
                class="w-4 h-4 accent-amber-400 rounded"
              />
              <span>在邀请文案中附带本房口令（仅本地浏览器会话记忆）</span>
            </label>
            <input
              v-if="includePwdInShare"
              v-model="sharePwdInput"
              type="text"
              maxlength="32"
              placeholder="输入当前房间密码以附带进文案"
              class="input-field py-1.5 text-xs font-mono"
            />
          </div>

          <div class="rounded-2xl bg-black/45 border border-white/10 p-3.5">
            <pre class="text-xs text-slate-200 whitespace-pre-wrap break-all font-sans leading-relaxed select-all">{{ inviteShareText }}</pre>
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
            <button
              type="button"
              class="btn btn-ghost px-3.5 py-2 rounded-xl text-xs font-semibold"
              @click="handleCopyInviteShare('link')"
            >
              {{ inviteCopiedMode === 'link' ? '✓ 已复制链接' : '🔗 仅复制链接' }}
            </button>
            <button
              type="button"
              class="btn btn-gold px-4 py-2 rounded-xl text-xs font-black"
              @click="handleCopyInviteShare('full')"
            >
              {{ inviteCopiedMode === 'full' ? '✓ 已复制文案' : '📋 复制完整邀请文案' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Room Owner Governance Modal -->
    <Transition name="modal">
      <div
        v-if="showOwnerModal"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto"
        @click.self="showOwnerModal = false"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-xl w-full p-6 space-y-5 my-auto max-h-[90vh] overflow-y-auto thin-scrollbar">
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 class="text-lg font-display font-black text-gold-gradient">⚙️ 房主治理控制台</h3>
              <p class="text-xs text-slate-400 mt-0.5">实时修改房间配置、访问密码、管理成员或解散房间</p>
            </div>
            <button
              type="button"
              class="w-8 h-8 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              @click="showOwnerModal = false"
            >
              ✕
            </button>
          </div>

          <div
            v-if="table.state && table.state.phase !== 'WAITING'"
            class="rounded-2xl bg-amber-500/10 border border-amber-400/35 px-3.5 py-2.5 text-xs text-amber-200"
          >
            ⚠️ 当前牌局正在进行中：仅支持修改房间名称与密码；底注规则、移出成员与解散房间需等待本局结束后操作。
          </div>

          <form class="space-y-3.5" @submit.prevent="handleSaveOwnerSettings">
            <div>
              <label class="block text-xs font-semibold text-slate-300 mb-1">房间名称</label>
              <input v-model="ownerForm.name" type="text" required maxlength="64" class="input-field py-2 text-sm" />
            </div>

            <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
              <div>
                <label class="block text-[11px] text-slate-400 mb-1">最低底注</label>
                <input
                  v-model.number="ownerForm.min_ante"
                  type="number"
                  min="1"
                  :disabled="Boolean(table.state && table.state.phase !== 'WAITING')"
                  class="input-field py-1.5 text-xs font-mono disabled:opacity-50"
                />
              </div>
              <div>
                <label class="block text-[11px] text-slate-400 mb-1">最高底注</label>
                <input
                  v-model.number="ownerForm.max_ante"
                  type="number"
                  min="1"
                  :disabled="Boolean(table.state && table.state.phase !== 'WAITING')"
                  class="input-field py-1.5 text-xs font-mono disabled:opacity-50"
                />
              </div>
              <div>
                <label class="block text-[11px] text-slate-400 mb-1">上庄门槛</label>
                <input
                  v-model.number="ownerForm.dealer_min_chips"
                  type="number"
                  min="100"
                  :disabled="Boolean(table.state && table.state.phase !== 'WAITING')"
                  class="input-field py-1.5 text-xs font-mono disabled:opacity-50"
                />
              </div>
              <div>
                <label class="block text-[11px] text-slate-400 mb-1">下注时限(秒)</label>
                <input
                  v-model.number="ownerForm.betting_timeout_seconds"
                  type="number"
                  min="5"
                  max="120"
                  :disabled="Boolean(table.state && table.state.phase !== 'WAITING')"
                  class="input-field py-1.5 text-xs font-mono disabled:opacity-50"
                />
              </div>
            </div>

            <div>
              <label class="block text-xs font-semibold text-slate-300 mb-1">单手赔付封顶（每人每局最高可赢，留空不封顶）</label>
              <input
                v-model="ownerForm.max_loss_per_round"
                type="number"
                :min="ownerForm.max_ante"
                placeholder="不封顶（仅按庄家余额爆仓保护）"
                :disabled="Boolean(table.state && table.state.phase !== 'WAITING')"
                class="input-field py-2 text-xs font-mono disabled:opacity-50"
              />
              <p class="mt-1 text-[11px] text-slate-400">
                采用欧美单手封顶：每位赢家纯利各自独立封顶（6 闲全赢最多赔 6×封顶）
              </p>
            </div>

            <div class="rounded-2xl bg-black/35 border border-white/10 p-3.5 space-y-2.5">
              <div class="flex items-center justify-between">
                <span class="text-xs font-semibold text-slate-200">房间密码设置</span>
                <span class="text-[11px] text-slate-400">
                  当前：{{ isPrivateRoom ? '🔒 私密房' : '🌐 公开房' }}
                </span>
              </div>
              <div class="grid grid-cols-3 gap-1.5">
                <button
                  type="button"
                  class="px-2 py-1.5 rounded-lg text-xs font-semibold border transition-colors"
                  :class="ownerForm.password_mode === 'keep' ? 'bg-amber-500/20 text-amber-200 border-amber-400/50' : 'bg-black/30 text-slate-400 border-white/10 hover:text-white'"
                  @click="ownerForm.password_mode = 'keep'"
                >
                  保持不变
                </button>
                <button
                  type="button"
                  class="px-2 py-1.5 rounded-lg text-xs font-semibold border transition-colors"
                  :class="ownerForm.password_mode === 'set' ? 'bg-amber-500/20 text-amber-200 border-amber-400/50' : 'bg-black/30 text-slate-400 border-white/10 hover:text-white'"
                  @click="ownerForm.password_mode = 'set'"
                >
                  设新密码
                </button>
                <button
                  type="button"
                  class="px-2 py-1.5 rounded-lg text-xs font-semibold border transition-colors"
                  :class="ownerForm.password_mode === 'clear' ? 'bg-emerald-500/20 text-emerald-200 border-emerald-400/50' : 'bg-black/30 text-slate-400 border-white/10 hover:text-white'"
                  @click="ownerForm.password_mode = 'clear'"
                >
                  取消密码
                </button>
              </div>
              <input
                v-if="ownerForm.password_mode === 'set'"
                v-model="ownerForm.password"
                type="text"
                minlength="4"
                maxlength="32"
                placeholder="输入 4~32 位新密码（保存后旧访客需重新解锁）"
                class="input-field py-2 text-xs font-mono"
              />
            </div>

            <div
              v-if="ownerError"
              class="text-xs text-rose-200 bg-rose-950/60 border border-rose-500/50 rounded-xl px-3.5 py-2"
            >
              ⚠️ {{ ownerError }}
            </div>

            <div class="flex items-center justify-end gap-2">
              <button
                type="button"
                class="btn btn-ghost px-3.5 py-2 rounded-xl text-xs font-semibold"
                @click="showOwnerModal = false"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="ownerSaving"
                class="btn btn-gold px-4 py-2 rounded-xl text-xs font-black disabled:opacity-50"
              >
                {{ ownerSaving ? '保存中…' : '保存房间设置' }}
              </button>
            </div>
          </form>

          <!-- Seated Human Members Management -->
          <div class="pt-4 border-t border-white/10 space-y-2.5">
            <div class="flex items-center justify-between">
              <span class="text-xs font-bold text-slate-200">在座真人成员管理</span>
              <span class="text-[11px] text-slate-400">{{ ownerKickableMembers.length }} 位其他玩家</span>
            </div>
            <div
              v-if="ownerKickableMembers.length === 0"
              class="text-xs text-slate-400 bg-black/25 border border-white/5 rounded-xl px-3.5 py-3 text-center"
            >
              当前暂无其他在座真人玩家
            </div>
            <div v-else class="space-y-1.5">
              <div
                v-for="m in ownerKickableMembers"
                :key="m.userId"
                class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-white/10"
              >
                <div class="min-w-0">
                  <div class="text-xs font-bold text-white truncate">{{ m.nickname }}</div>
                  <div class="text-[11px] text-slate-400 font-mono">
                    {{ m.roleLabel }} · 🪙 {{ m.chips.toLocaleString() }}
                  </div>
                </div>
                <button
                  type="button"
                  :disabled="Boolean(table.state && table.state.phase !== 'WAITING') || ownerKickingUserId === m.userId"
                  class="btn btn-danger-ghost px-2.5 py-1 rounded-lg text-[11px] font-bold shrink-0 disabled:opacity-45"
                  @click="handleOwnerKick(m.userId, m.nickname)"
                >
                  {{ ownerKickingUserId === m.userId ? '移出中…' : '移出房间' }}
                </button>
              </div>
            </div>
          </div>

          <!-- Danger Zone: Dissolve Room -->
          <div class="pt-4 border-t border-rose-500/20 flex items-center justify-between gap-3">
            <div>
              <div class="text-xs font-bold text-rose-300">危险操作：解散房间</div>
              <div class="text-[11px] text-slate-400">仅在等待阶段且无其他玩家在座时可永久关闭本房</div>
            </div>
            <button
              type="button"
              :disabled="ownerDeleting || Boolean(table.state && table.state.phase !== 'WAITING')"
              class="btn btn-danger-ghost px-3.5 py-2 rounded-xl text-xs font-bold shrink-0 disabled:opacity-45"
              @click="requestOwnerDeleteRoom"
            >
              {{ ownerDeleting ? '解散中…' : '🗑️ 解散房间' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Custom Confirm Dissolve Room Modal -->
    <Transition name="modal">
      <div
        v-if="showConfirmDissolveRoom"
        class="fixed inset-0 z-[60] bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="showConfirmDissolveRoom = false"
      >
        <div class="modal-panel glass-panel border border-rose-500/45 rounded-3xl max-w-sm w-full p-6 space-y-4 shadow-2xl shadow-black/85">
          <div class="flex items-start gap-3">
            <div class="w-10 h-10 rounded-2xl bg-rose-500/15 border border-rose-400/40 flex items-center justify-center text-rose-300 shrink-0">
              <svg class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <polyline points="3 6 5 6 21 6" />
                <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                <path d="M10 11v6" />
                <path d="M14 11v6" />
                <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
              </svg>
            </div>
            <div class="min-w-0">
              <h3 class="text-base font-display font-black text-white">确认永久解散房间</h3>
              <p class="text-xs text-slate-300 mt-1 leading-relaxed">
                确定永久解散房间「<span class="text-white font-semibold">{{ displayRoomName }}</span>」吗？解散后将立即关闭牌桌且无法恢复。
              </p>
            </div>
          </div>
          <div class="flex justify-end gap-2 pt-1">
            <button
              type="button"
              :disabled="ownerDeleting"
              class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold disabled:opacity-50"
              @click="showConfirmDissolveRoom = false"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="ownerDeleting"
              class="btn px-4 py-2 rounded-xl text-xs font-black bg-gradient-to-r from-rose-600 to-rose-500 hover:from-rose-500 hover:to-rose-400 text-white border border-rose-300/40 disabled:opacity-50"
              @click="confirmOwnerDeleteRoom"
            >
              {{ ownerDeleting ? '解散中…' : '确认解散' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Keyboard Shortcuts Help Modal -->
    <Transition name="modal">
      <div
        v-if="showShortcutsModal"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="showShortcutsModal = false"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6 space-y-4">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-lg font-display font-black text-gold-gradient">⌨️ 牌桌快捷键</h3>
              <p class="text-xs text-slate-400 mt-0.5">桌面端快捷操盘，输入框激活时自动暂停</p>
            </div>
            <button
              type="button"
              class="w-8 h-8 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              @click="showShortcutsModal = false"
            >
              ✕
            </button>
          </div>

          <div class="space-y-2 text-xs">
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">准备 / 开始发牌 / 确认底注 / 跳过动画</span>
              <span class="flex items-center gap-1">
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-amber-200">Space</kbd>
                <span class="text-slate-500">/</span>
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-amber-200">Enter</kbd>
              </span>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">下注阶段快捷筹码档位</span>
              <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-amber-200">1 ~ 5</kbd>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">决策阶段：跟注加注 (Call 2x)</span>
              <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-emerald-200">C</kbd>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">决策阶段：弃牌 (Fold，保留强牌二次确认)</span>
              <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-rose-200">F</kbd>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">打开 / 收起快捷互动表情面板</span>
              <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-amber-200">E</kbd>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">切换庄家第一视角 / 经典视角（坐庄时）</span>
              <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-amber-200">V</kbd>
            </div>
            <div class="flex items-center justify-between py-1.5 border-b border-white/10">
              <span class="text-slate-300">切换自动理牌 / 静音开关</span>
              <span class="flex items-center gap-1">
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-slate-200">S</kbd>
                <span class="text-slate-500">/</span>
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-slate-200">M</kbd>
              </span>
            </div>
            <div class="flex items-center justify-between py-1.5">
              <span class="text-slate-300">显示帮助 / 关闭弹窗</span>
              <span class="flex items-center gap-1">
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-slate-200">?</kbd>
                <span class="text-slate-500">/</span>
                <kbd class="px-2 py-0.5 rounded bg-slate-800 border border-white/20 font-mono text-[11px] text-slate-200">Esc</kbd>
              </span>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </div>
</template>
