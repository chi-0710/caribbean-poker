<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  createRoomApi,
  deleteRoomApi,
  fetchCaptchaApi,
  fetchRoomsApi,
  getOwnedRoomPasswordHint,
  getRoomToken,
  quickJoinRoomApi,
  setOwnedRoomPasswordHint,
  startPracticeRoomApi,
} from '../api/client'
import AnimatedNumber from '../components/AnimatedNumber.vue'
import CaptchaField from '../components/CaptchaField.vue'
import FloatingSuits from '../components/FloatingSuits.vue'
import PlayingCard from '../components/PlayingCard.vue'
import { useAuthStore } from '../stores/auth'
import type { RoomSummary } from '../types/game'
import { buildInviteShareText, copyToClipboard } from '../utils/invite'
import { soundEngine } from '../utils/sound'

const router = useRouter()
const auth = useAuthStore()

const rooms = ref<RoomSummary[]>([])
const loading = ref(false)
const loaded = ref(false)
const loadError = ref('')
const reliefFeedback = ref<{ kind: 'success' | 'error'; text: string } | null>(null)
const lobbyToast = ref<{ kind: 'success' | 'error'; text: string } | null>(null)
const showCreateModal = ref(false)
const creating = ref(false)
const createError = ref('')
const loggingOut = ref(false)
const quickJoining = ref(false)
const showPracticeModal = ref(false)
const practiceLevel = ref<'rookie' | 'standard'>('rookie')
const practiceBots = ref(1)
const startingPractice = ref(false)
const showUpgradeModal = ref(false)
const upgradeUsername = ref('')
const upgradeNickname = ref('')
const upgradePassword = ref('')
const upgradeConfirm = ref('')
const upgrading = ref(false)
const upgradeError = ref('')
const deletingRoomId = ref<number | null>(null)
const pendingDeleteRoom = ref<RoomSummary | null>(null)
const lobbyMuted = ref(soundEngine.isMuted())
const roomFilter = ref<'all' | 'open_dealer' | 'waiting' | 'playing' | 'private'>('all')
const jumpRoomInput = ref('')
const jumpRoomError = ref('')

const newRoomName = ref('')
const newMinAnte = ref(10)
const newMaxAnte = ref(200)
const newDealerMinChips = ref(2000)
const newMaxLossPerRound = ref('')
const newBettingTimeoutSeconds = ref(20)
const newRoomIsPrivate = ref(false)
const newRoomPassword = ref('')
const showNewRoomPassword = ref(false)

watch(newMinAnte, (val) => {
  const num = Number(val)
  if (Number.isFinite(num) && num >= 1) {
    const minRequired = Math.max(100, Math.floor(num) * 10)
    if (Number(newDealerMinChips.value) < minRequired) {
      newDealerMinChips.value = minRequired
    }
  }
})

function toggleLobbyMute() {
  lobbyMuted.value = soundEngine.toggleMute()
  if (!lobbyMuted.value) {
    soundEngine.playChip()
  }
}

function localizeValidationDetail(
  detail: string | { msg?: string }[] | undefined,
  fallback: string
): string {
  const mapSingle = (raw: string): string => {
    const cleaned = raw.replace(/^Value error,\s*/i, '').trim()
    if (/max_ante must be greater than or equal to min_ante/i.test(cleaned)) {
      return '最大底注不能小于最小底注'
    }
    if (/dealer_min_chips must be at least 10x min_ante/i.test(cleaned)) {
      return '上庄最低筹码门槛不能小于最小底注的 10 倍'
    }
    if (/max_loss_per_round must be greater than or equal to max_ante/i.test(cleaned)) {
      return '单手赔付封顶不能小于最大底注'
    }
    return cleaned || fallback
  }
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => mapSingle(d.msg || '')).filter(Boolean)
    return msgs.length > 0 ? msgs.join('；') : fallback
  }
  return typeof detail === 'string' && detail.trim() ? mapSingle(detail) : fallback
}

const SPACE_OR_CTRL_RE = /[\s\u0000-\u001f\u007f-\u009f]/
const PASSCODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'

const totalOnlinePlayers = computed(() =>
  rooms.value.reduce((sum, r) => sum + r.player_count + (r.has_dealer ? 1 : 0), 0)
)
const openDealerRoomsCount = computed(() => rooms.value.filter((r) => !r.has_dealer).length)
const playingRoomsCount = computed(() => rooms.value.filter((r) => r.phase !== 'WAITING').length)
const privateRoomsCount = computed(() => rooms.value.filter((r) => r.is_private).length)

const filteredRooms = computed(() => {
  if (roomFilter.value === 'open_dealer') return rooms.value.filter((r) => !r.has_dealer)
  if (roomFilter.value === 'waiting') return rooms.value.filter((r) => r.phase === 'WAITING')
  if (roomFilter.value === 'playing') return rooms.value.filter((r) => r.phase !== 'WAITING')
  if (roomFilter.value === 'private') return rooms.value.filter((r) => r.is_private)
  return rooms.value
})

function hasLocalAccess(room: RoomSummary): boolean {
  if (!room.is_private) return true
  return Boolean(room.has_access || getRoomToken(room.id))
}

function openCreateModal() {
  createError.value = ''
  showCreateModal.value = true
}

function closeCreateModal() {
  showCreateModal.value = false
  createError.value = ''
}

function generateRandomPasscode() {
  const length = 6
  const bytes = new Uint8Array(length)
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes)
  } else {
    for (let i = 0; i < length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256)
    }
  }
  let code = ''
  for (let i = 0; i < length; i += 1) {
    code += PASSCODE_ALPHABET[bytes[i] % PASSCODE_ALPHABET.length]
  }
  newRoomPassword.value = code
  showNewRoomPassword.value = true
  createError.value = ''
}

async function handleJumpToRoom() {
  jumpRoomError.value = ''
  const raw = jumpRoomInput.value.trim().replace(/^#/, '')
  if (!raw) {
    jumpRoomError.value = '请输入房间号'
    return
  }
  if (!/^\d+$/.test(raw)) {
    jumpRoomError.value = '房间号必须为正整数'
    return
  }
  const id = Number(raw)
  if (!Number.isSafeInteger(id) || id < 1) {
    jumpRoomError.value = '请输入有效房间号'
    return
  }
  jumpRoomInput.value = ''
  await router.push({ name: 'room', params: { id } })
}

async function loadRooms() {
  loading.value = true
  loadError.value = ''
  try {
    await Promise.all([auth.refreshMe(), auth.refreshReliefStatus()])
    const fetched = await fetchRoomsApi()
    // Keep Lobby clean by hiding idle empty solo practice rooms (reused automatically via AI Practice button)
    rooms.value = fetched.filter(
      (r) =>
        !(
          r.is_private &&
          r.name.includes('单人练习') &&
          r.phase === 'WAITING' &&
          !r.has_dealer &&
          r.player_count === 0
        )
    )
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    loadError.value = typeof detail === 'string' ? detail : '加载房间列表失败，请检查网络后重试'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

async function handleClaimRelief() {
  reliefFeedback.value = null
  try {
    const res = await auth.claimRelief()
    if (res) {
      soundEngine.playWin()
      reliefFeedback.value = { kind: 'success', text: res.message }
    }
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    reliefFeedback.value = {
      kind: 'error',
      text: typeof detail === 'string' && detail ? detail : '领取救济金失败，请稍后重试',
    }
    void auth.refreshReliefStatus()
  }
}

function formatReliefReset(iso: string) {
  return new Date(iso).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

let lobbyToastTimer: number | null = null
function showLobbyToast(kind: 'success' | 'error', text: string) {
  lobbyToast.value = { kind, text }
  if (lobbyToastTimer) window.clearTimeout(lobbyToastTimer)
  lobbyToastTimer = window.setTimeout(() => {
    lobbyToast.value = null
  }, 3600)
}

async function handleQuickJoin() {
  if (quickJoining.value) return
  quickJoining.value = true
  try {
    const res = await quickJoinRoomApi()
    const query: Record<string, string> = {}
    if (res.auto_sit) {
      query.autosit = '1'
      if (res.suggested_seat_no) {
        query.seat = String(res.suggested_seat_no)
      }
    }
    await router.push({ name: 'room', params: { id: res.room_id }, query })
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    showLobbyToast('error', typeof detail === 'string' && detail ? detail : '快速开局匹配失败，请重试')
  } finally {
    quickJoining.value = false
  }
}

async function handleStartPractice() {
  if (startingPractice.value) return
  startingPractice.value = true
  try {
    const res = await startPracticeRoomApi({
      level: practiceLevel.value,
      bot_players: practiceBots.value,
    })
    showPracticeModal.value = false
    const query: Record<string, string> = {}
    if (res.auto_sit) {
      query.autosit = '1'
      if (res.suggested_seat_no) {
        query.seat = String(res.suggested_seat_no)
      }
    }
    await router.push({ name: 'room', params: { id: res.room_id }, query })
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    showLobbyToast('error', typeof detail === 'string' && detail ? detail : '创建 AI 单人练习桌失败')
  } finally {
    startingPractice.value = false
  }
}

const upgradeCaptchaRef = ref<InstanceType<typeof CaptchaField> | null>(null)
const upgradeCaptchaId = ref('')
const upgradeCaptchaCode = ref('')
const upgradeCaptchaEnabled = ref(true)
const fetchUpgradeCaptcha = () => fetchCaptchaApi('upgrade_guest')

function openUpgradeModal() {
  upgradeError.value = ''
  upgradeUsername.value = ''
  upgradeNickname.value = auth.user?.nickname ?? ''
  upgradePassword.value = ''
  upgradeConfirm.value = ''
  upgradeCaptchaId.value = ''
  upgradeCaptchaCode.value = ''
  showUpgradeModal.value = true
}

async function handleUpgradeGuest() {
  upgradeError.value = ''
  const uname = upgradeUsername.value.trim()
  const nick = upgradeNickname.value.trim()
  if (!/^[a-zA-Z0-9_]{3,30}$/.test(uname)) {
    upgradeError.value = '用户名只能包含字母、数字和下划线，长度 3~30 位'
    return
  }
  if (!nick || nick.length > 30) {
    upgradeError.value = '请输入 1~30 位有效昵称'
    return
  }
  if (upgradePassword.value.length < 8 || !/[A-Za-z]/.test(upgradePassword.value) || !/\d/.test(upgradePassword.value)) {
    upgradeError.value = '密码至少 8 位且需同时包含字母和数字'
    return
  }
  if (upgradePassword.value !== upgradeConfirm.value) {
    upgradeError.value = '两次输入的密码不一致'
    return
  }
  if (upgradeCaptchaEnabled.value && upgradeCaptchaCode.value.trim().length < 4) {
    upgradeError.value = '请输入 4 位图形验证码'
    return
  }
  upgrading.value = true
  try {
    const captchaPayload = upgradeCaptchaEnabled.value
      ? { captchaId: upgradeCaptchaId.value, captchaCode: upgradeCaptchaCode.value.trim() }
      : undefined
    await auth.upgradeGuest(uname, nick, upgradePassword.value, captchaPayload)
    showUpgradeModal.value = false
    soundEngine.playWin()
    showLobbyToast('success', '已成功升级为正式账号！已发放 10,000 正式初始筹码，现可畅玩全部牌桌。')
    void loadRooms()
    void auth.refreshReliefStatus()
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string | { msg?: string }[] } } })?.response?.data?.detail
    upgradeError.value = Array.isArray(detail) ? detail.map((d) => d.msg).join('；') : detail || '绑定失败，请检查输入'
    void upgradeCaptchaRef.value?.refresh({ clearInput: true })
  } finally {
    upgrading.value = false
  }
}

async function handleShareRoomCard(room: RoomSummary) {
  const resolved = router.resolve({ name: 'room', params: { id: room.id } })
  const inviteUrl = new URL(resolved.href, window.location.origin).toString()
  const pwdHint = room.is_private && room.created_by === auth.user?.id ? getOwnedRoomPasswordHint(room.id) : null
  const text = buildInviteShareText({
    roomId: room.id,
    roomName: room.name,
    inviteUrl,
    minAnte: room.min_ante,
    maxAnte: room.max_ante,
    dealerMinChips: room.dealer_min_chips,
    maxLossPerRound: room.max_loss_per_round,
    bettingTimeoutSeconds: room.betting_timeout_seconds,
    seatedCount: room.player_count + (room.has_dealer ? 1 : 0),
    isPrivate: room.is_private,
    includePassword: false,
    passwordText: pwdHint,
  })
  const ok = await copyToClipboard(text)
  showLobbyToast(
    ok ? 'success' : 'error',
    ok ? `已复制「${room.name}」邀请文案，可直接发给好友` : '复制失败，请手动进入房间后复制'
  )
}

function requestDeleteOwnedRoom(room: RoomSummary) {
  if (deletingRoomId.value !== null) return
  pendingDeleteRoom.value = room
}

async function confirmDeleteOwnedRoom() {
  const room = pendingDeleteRoom.value
  if (!room || deletingRoomId.value !== null) return
  deletingRoomId.value = room.id
  try {
    await deleteRoomApi(room.id)
    pendingDeleteRoom.value = null
    showLobbyToast('success', `已解散房间「${room.name}」`)
    await loadRooms()
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    pendingDeleteRoom.value = null
    showLobbyToast('error', typeof detail === 'string' && detail ? detail : '无法解散房间（可能仍有玩家在座）')
  } finally {
    deletingRoomId.value = null
  }
}

async function handleCreateRoom() {
  createError.value = ''
  const trimmedName = newRoomName.value.trim()
  if (trimmedName.length < 2 || trimmedName.length > 60) {
    createError.value = '房间名称长度需为 2~60 个字符'
    return
  }
  const minAnte = Number(newMinAnte.value)
  const maxAnte = Number(newMaxAnte.value)
  const dealerMin = Number(newDealerMinChips.value)
  if (!Number.isInteger(minAnte) || minAnte < 1) {
    createError.value = '最小底注必须为正整数'
    return
  }
  if (!Number.isInteger(maxAnte) || maxAnte < minAnte) {
    createError.value = '最大底注不能小于最小底注'
    return
  }
  if (!Number.isInteger(dealerMin) || dealerMin < Math.max(100, minAnte * 10)) {
    createError.value = `上庄最低筹码门槛不能小于最小底注的 10 倍（≥ ${Math.max(100, minAnte * 10).toLocaleString()}）`
    return
  }
  const rawMaxLoss = String(newMaxLossPerRound.value ?? '').trim()
  let parsedMaxLoss: number | null = null
  if (rawMaxLoss !== '') {
    if (!/^\d+$/.test(rawMaxLoss)) {
      createError.value = '单手赔付封顶金额必须为正整数，或留空表示不限制'
      return
    }
    parsedMaxLoss = Number(rawMaxLoss)
    if (!Number.isSafeInteger(parsedMaxLoss) || parsedMaxLoss < maxAnte) {
      createError.value = `单手赔付封顶金额必须大于等于最大底注（≥ ${maxAnte.toLocaleString()}）`
      return
    }
  }
  const parsedBettingTimeout = Number(newBettingTimeoutSeconds.value)
  if (!Number.isInteger(parsedBettingTimeout) || parsedBettingTimeout < 5 || parsedBettingTimeout > 120) {
    createError.value = '下注时间需为 5~120 秒之间的整数'
    return
  }
  if (newRoomIsPrivate.value) {
    const pwd = newRoomPassword.value
    if (pwd.length < 4 || pwd.length > 32) {
      createError.value = '房间密码长度需为 4~32 位'
      return
    }
    if (SPACE_OR_CTRL_RE.test(pwd)) {
      createError.value = '房间密码不能包含空格或控制字符'
      return
    }
  }
  creating.value = true
  try {
    const payload: {
      name: string
      min_ante: number
      max_ante: number
      dealer_min_chips: number
      max_loss_per_round?: number | null
      betting_timeout_seconds: number
      password?: string
    } = {
      name: newRoomName.value.trim(),
      min_ante: Number(newMinAnte.value),
      max_ante: Number(newMaxAnte.value),
      dealer_min_chips: Number(newDealerMinChips.value),
      max_loss_per_round: parsedMaxLoss,
      betting_timeout_seconds: parsedBettingTimeout,
    }
    const createdPwd = newRoomIsPrivate.value ? newRoomPassword.value : ''
    if (newRoomIsPrivate.value) {
      payload.password = createdPwd
    }
    const created = await createRoomApi(payload)
    if (createdPwd) {
      setOwnedRoomPasswordHint(created.id, createdPwd)
    }
    showCreateModal.value = false
    newRoomName.value = ''
    newMaxLossPerRound.value = ''
    newBettingTimeoutSeconds.value = 20
    newRoomIsPrivate.value = false
    newRoomPassword.value = ''
    showNewRoomPassword.value = false
    await router.push({ name: 'room', params: { id: created.id } })
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string | { msg?: string }[] } } })?.response?.data?.detail
    createError.value = localizeValidationDetail(detail, '创建失败，请检查参数后重试')
  } finally {
    creating.value = false
  }
}

async function handleLogout() {
  if (loggingOut.value) return
  loggingOut.value = true
  try {
    await auth.logout()
  } finally {
    loggingOut.value = false
    await router.push({ name: 'auth' })
  }
}

function phaseInfo(phase: string) {
  const map: Record<string, { text: string; dot: string; cls: string }> = {
    WAITING: { text: '等待开局', dot: 'bg-slate-300', cls: 'bg-slate-500/15 text-slate-200 border-slate-400/30' },
    BETTING: { text: '下注中', dot: 'bg-amber-400', cls: 'bg-amber-500/15 text-amber-200 border-amber-400/40' },
    ACTION: { text: '决策中', dot: 'bg-sky-400', cls: 'bg-sky-500/15 text-sky-200 border-sky-400/40' },
    SHOWDOWN: { text: '摊牌结算', dot: 'bg-emerald-400', cls: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/40' },
  }
  return map[phase] || { text: phase, dot: 'bg-slate-300', cls: 'bg-slate-500/15 text-slate-200 border-slate-400/30' }
}

/** Positions of 6 player seats around a mini oval table (percent). */
const MINI_SEATS = [
  { left: 8, top: 52 },
  { left: 22, top: 84 },
  { left: 41, top: 96 },
  { left: 59, top: 96 },
  { left: 78, top: 84 },
  { left: 92, top: 52 },
]

onMounted(loadRooms)
</script>

<template>
  <div class="relative min-h-screen casino-bg flex flex-col">
    <FloatingSuits :count="14" />

    <!-- Top Header -->
    <header class="sticky top-0 z-20 glass-panel !border-x-0 !border-t-0">
      <div class="max-w-7xl mx-auto px-3 sm:px-6 h-16 flex items-center justify-between gap-2 sm:gap-4">
        <div class="flex items-center gap-2 sm:gap-3 min-w-0">
          <span
            class="w-8 h-8 sm:w-10 sm:h-10 rounded-xl bg-gradient-to-br from-amber-200 via-amber-400 to-amber-600 flex items-center justify-center text-slate-950 text-base sm:text-xl font-black shadow-lg shadow-amber-500/30 ring-1 ring-amber-200/70 shrink-0"
          >
            ♠
          </span>
          <div class="min-w-0">
            <h1 class="font-display font-black text-sm sm:text-lg leading-tight text-gold-gradient truncate">加勒比扑克大厅</h1>
            <p class="hidden md:block text-[10px] tracking-[0.3em] text-amber-200/50">CARIBBEAN STUD POKER · VIP LOUNGE</p>
          </div>
        </div>

        <div class="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
          <div class="flex items-center gap-1.5 sm:gap-2.5 px-2.5 sm:pl-1.5 sm:pr-3.5 py-1 rounded-full bg-black/50 border border-amber-400/30 shadow-inner text-xs sm:text-sm shrink-0">
            <span class="hidden sm:flex w-7 h-7 rounded-full bg-gradient-to-br from-emerald-400 to-teal-600 items-center justify-center text-xs font-black text-white ring-1 ring-emerald-200/50">
              {{ (auth.user?.nickname?.[0] ?? '?').toUpperCase() }}
            </span>
            <span class="hidden sm:inline font-semibold text-white max-w-[120px] truncate">{{ auth.user?.nickname }}</span>
            <span class="hidden sm:block h-3.5 w-px bg-white/10" />
            <span class="text-amber-300 font-mono font-bold flex items-center gap-1">
              <span>🪙</span>
              <AnimatedNumber :value="auth.user?.chips ?? 0" />
            </span>
          </div>
          <button
            v-if="auth.isGuest"
            type="button"
            class="btn px-2.5 sm:px-3 py-1.5 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/50 text-xs font-extrabold text-cyan-200 shrink-0"
            @click="openUpgradeModal"
          >
            <span>✨</span>
            <span class="hidden sm:inline"> 升级正式账号</span>
            <span class="sm:hidden"> 升级</span>
          </button>
          <button
            type="button"
            class="btn btn-ghost px-2.5 py-1.5 rounded-xl text-xs font-semibold shrink-0 flex items-center gap-1"
            :class="lobbyMuted ? 'text-slate-400 border-white/10' : 'text-amber-200 border-amber-400/30'"
            :title="lobbyMuted ? '已静音，点击开启全局音效' : '音效已开启，点击静音'"
            @click="toggleLobbyMute"
          >
            <svg v-if="lobbyMuted" class="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
              <line x1="23" y1="9" x2="17" y2="15" />
              <line x1="17" y1="9" x2="23" y2="15" />
            </svg>
            <svg v-else class="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
              <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
              <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
            </svg>
            <span class="hidden md:inline">{{ lobbyMuted ? '已静音' : '音效开' }}</span>
          </button>
          <button class="btn btn-ghost px-2.5 sm:px-3.5 py-1.5 rounded-xl text-xs font-semibold shrink-0" @click="router.push({ name: 'history' })">
            <span>📜</span>
            <span class="hidden sm:inline"> 战绩与流水</span>
            <span class="sm:hidden"> 战绩</span>
          </button>
          <button
            :disabled="loggingOut"
            class="btn px-2.5 sm:px-3.5 py-1.5 rounded-xl bg-rose-950/60 hover:bg-rose-800/70 border border-rose-800/60 text-xs font-semibold text-rose-200 disabled:opacity-60 shrink-0"
            @click="handleLogout"
          >
            <span class="hidden sm:inline">{{ loggingOut ? '退出中...' : '安全退出' }}</span>
            <span class="sm:hidden">{{ loggingOut ? '…' : '退出' }}</span>
          </button>
        </div>
      </div>
    </header>

    <main class="relative max-w-7xl w-full mx-auto px-4 sm:px-6 py-7 flex-1">
      <!-- Hero banner -->
      <section
        class="relative overflow-hidden rounded-3xl felt-table border border-amber-400/35 px-6 sm:px-10 py-8 mb-8 animate-fade-up shadow-[0_24px_60px_rgba(0,0,0,0.55)]"
      >
        <div class="pointer-events-none absolute inset-x-12 top-0 h-px bg-gradient-to-r from-transparent via-amber-200/70 to-transparent" />
        <div class="absolute -right-24 -top-24 w-72 h-72 rounded-full border-[18px] border-dashed border-amber-300/10 animate-spin-slow" />
        <div class="relative flex flex-col lg:flex-row items-center justify-between gap-6">
          <div class="text-center lg:text-left">
            <p class="text-[11px] tracking-[0.42em] text-amber-200/75 mb-2 font-semibold">WELCOME BACK TO THE TABLE</p>
            <h2 class="text-3xl sm:text-4xl font-display font-black text-white leading-tight">
              欢迎回来，<span class="text-gold-gradient">{{ auth.user?.nickname }}</span>
            </h2>
            <p class="text-sm text-emerald-100/80 mt-2">
              满足 1 庄 + 至少 1 闲即可开局，支持随时召唤 AI 荷官 / AI 牌手陪练，空位支持中途入座等下局
            </p>

            <!-- Live lobby stats chips -->
            <div class="flex flex-wrap items-center justify-center lg:justify-start gap-2.5 mt-4">
              <div class="px-3 py-1.5 rounded-xl bg-black/35 border border-white/10 text-xs flex items-center gap-2">
                <span class="text-slate-400">开放牌桌</span>
                <span class="font-mono font-black text-amber-300">{{ rooms.length }}</span>
              </div>
              <div class="px-3 py-1.5 rounded-xl bg-black/35 border border-white/10 text-xs flex items-center gap-2">
                <span class="text-slate-400">在桌玩家</span>
                <span class="font-mono font-black text-emerald-300">{{ totalOnlinePlayers }}</span>
              </div>
              <div class="px-3 py-1.5 rounded-xl bg-black/35 border border-white/10 text-xs flex items-center gap-2">
                <span class="text-slate-400">可抢庄席位</span>
                <span class="font-mono font-black text-sky-300">{{ openDealerRoomsCount }}</span>
              </div>
            </div>

            <div class="flex flex-wrap items-center justify-center lg:justify-start gap-2.5 sm:gap-3 mt-5">
              <button
                v-if="!auth.isGuest"
                type="button"
                :disabled="quickJoining"
                class="btn btn-emerald px-5 py-2.5 rounded-xl text-sm font-black animate-glow-pulse disabled:opacity-60"
                @click="handleQuickJoin"
              >
                {{ quickJoining ? '匹配牌桌中...' : '⚡ 快速开局' }}
              </button>
              <button
                type="button"
                class="btn px-5 py-2.5 rounded-xl text-sm font-black"
                :class="auth.isGuest ? 'btn-gold animate-glow-pulse' : 'btn-cyan'"
                @click="showPracticeModal = true"
              >
                🤖 AI 单人练习
              </button>
              <button
                v-if="auth.isGuest"
                type="button"
                class="btn btn-emerald px-5 py-2.5 rounded-xl text-sm font-black"
                @click="openUpgradeModal"
              >
                ✨ 升级正式账号（领 10,000 筹码）
              </button>
              <button
                v-else
                class="btn btn-gold px-5 py-2.5 rounded-xl text-sm font-black"
                @click="openCreateModal"
              >
                ＋ 创建新房间
              </button>
              <button class="btn btn-ghost px-4 py-2.5 rounded-xl text-sm font-semibold" :disabled="loading" @click="loadRooms">
                <span class="inline-block" :class="loading ? 'animate-spin' : ''">↻</span>
                {{ loading ? '刷新中...' : '刷新列表' }}
              </button>
              <button
                v-if="auth.reliefStatus?.enabled && auth.reliefStatus.eligible"
                type="button"
                :disabled="auth.claimingRelief"
                class="btn btn-emerald px-4 py-2.5 rounded-xl text-sm font-black animate-glow-pulse disabled:opacity-60 inline-flex items-center gap-1.5"
                @click="handleClaimRelief"
              >
                <svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="10" />
                  <circle cx="12" cy="12" r="4" />
                  <line x1="4.93" y1="4.93" x2="9.17" y2="9.17" />
                  <line x1="14.83" y1="14.83" x2="19.07" y2="19.07" />
                  <line x1="14.83" y1="9.17" x2="19.07" y2="4.93" />
                  <line x1="4.93" y1="19.07" x2="9.17" y2="14.83" />
                </svg>
                <span>
                  {{
                    auth.claimingRelief
                      ? '领取中...'
                      : `领每日低保 +${auth.reliefStatus.grant_amount.toLocaleString()}`
                  }}
                </span>
              </button>
              <span
                v-else-if="auth.reliefStatus?.enabled"
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-black/30 border border-white/10 text-xs text-slate-300"
                :title="auth.reliefStatus.reason || '每日低保救济金'"
              >
                <svg class="w-3.5 h-3.5 text-amber-300 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="10" />
                  <circle cx="12" cy="12" r="4" />
                  <line x1="4.93" y1="4.93" x2="9.17" y2="9.17" />
                  <line x1="14.83" y1="14.83" x2="19.07" y2="19.07" />
                  <line x1="14.83" y1="9.17" x2="19.07" y2="4.93" />
                  <line x1="4.93" y1="19.07" x2="9.17" y2="14.83" />
                </svg>
                <span>每日低保：余 {{ auth.reliefStatus.remaining_today }}/{{ auth.reliefStatus.daily_limit }} 次（余额 &lt; {{ auth.reliefStatus.threshold.toLocaleString() }} 可领）</span>
              </span>
            </div>
          </div>

          <div class="relative h-36 w-64 shrink-0 hidden sm:block" aria-hidden="true">
            <div
              v-for="(c, i) in ['AH', 'KH', 'QH', 'JH', 'TH']"
              :key="c"
              class="absolute left-1/2 bottom-0 origin-bottom"
              :style="{ transform: `translateX(-50%) rotate(${(i - 2) * 14}deg)` }"
            >
              <div class="hover:-translate-y-3 transition-transform duration-300">
                <PlayingCard :code="c" size="lg" :deal-index="i" />
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- Guest Sandbox Isolation Notice -->
      <section
        v-if="auth.isGuest"
        class="mb-6 rounded-2xl border border-cyan-400/40 bg-gradient-to-r from-cyan-950/65 via-slate-900/85 to-amber-950/50 p-4 sm:px-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 backdrop-blur-md"
      >
        <div class="flex items-start sm:items-center gap-3 min-w-0">
          <div class="w-10 h-10 rounded-xl bg-cyan-500/20 border border-cyan-400/45 flex items-center justify-center text-xl shrink-0">
            🧪
          </div>
          <div class="min-w-0">
            <h3 class="text-sm font-black text-cyan-200">游客 AI 试玩沙盒模式（与正式服隔离）</h3>
            <p class="text-xs text-slate-300 mt-0.5 leading-relaxed">
              试玩账号仅限在「AI 单人练习桌」免费练手，不可进入正式玩家牌桌、不可领取正式救济金；试玩筹码与战绩不带入正式服。升级为正式账号后将统一发放
              <strong class="text-amber-300 font-mono">10,000</strong> 正式初始筹码并开启全新生涯战绩！
            </p>
          </div>
        </div>
        <button
          type="button"
          class="btn btn-gold px-4 py-2 rounded-xl text-xs font-black shrink-0"
          @click="openUpgradeModal"
        >
          ✨ 立即升级正式账号
        </button>
      </section>

      <!-- Bankruptcy / Daily Relief Banner when low on chips or feedback present -->
      <section
        v-if="
          auth.reliefStatus?.enabled &&
          ((auth.user?.chips ?? 0) < auth.reliefStatus.threshold || reliefFeedback)
        "
        class="mb-6 rounded-2xl border p-4 sm:px-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 backdrop-blur-md"
        :class="
          auth.reliefStatus.eligible
            ? 'bg-gradient-to-r from-amber-950/75 via-emerald-950/75 to-slate-900/85 border-amber-400/55 shadow-[0_12px_32px_rgba(251,191,36,0.12)]'
            : reliefFeedback?.kind === 'success'
              ? 'bg-emerald-950/60 border-emerald-400/45'
              : 'bg-slate-900/80 border-slate-700/80'
        "
      >
        <div class="flex items-start sm:items-center gap-3 min-w-0">
          <div class="w-10 h-10 rounded-xl bg-amber-500/20 border border-amber-400/40 flex items-center justify-center text-amber-300 shrink-0">
            <svg class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="10" />
              <circle cx="12" cy="12" r="4" />
              <line x1="4.93" y1="4.93" x2="9.17" y2="9.17" />
              <line x1="14.83" y1="14.83" x2="19.07" y2="19.07" />
              <line x1="14.83" y1="9.17" x2="19.07" y2="4.93" />
              <line x1="4.93" y1="19.07" x2="9.17" y2="14.83" />
            </svg>
          </div>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="text-sm font-black text-amber-200">破产救济金 · 每日低保</h3>
              <span class="text-[11px] font-mono px-2 py-0.5 rounded-full bg-black/35 border border-white/10 text-slate-200">
                今日剩余 {{ auth.reliefStatus.remaining_today }} / {{ auth.reliefStatus.daily_limit }} 次
              </span>
            </div>
            <p v-if="reliefFeedback" class="text-xs mt-1" :class="reliefFeedback.kind === 'success' ? 'text-emerald-200 font-semibold' : 'text-rose-200'">
              {{ reliefFeedback.text }}
            </p>
            <p v-else-if="auth.reliefStatus.eligible" class="text-xs text-slate-200/90 mt-1">
              当前余额低于 {{ auth.reliefStatus.threshold.toLocaleString() }} 筹码，可免费领取
              <strong class="text-amber-300 font-mono">+{{ auth.reliefStatus.grant_amount.toLocaleString() }}</strong>
              救济金重返牌桌！
            </p>
            <p v-else class="text-xs text-slate-400 mt-1">
              {{ auth.reliefStatus.reason }}（下次额度刷新：{{ formatReliefReset(auth.reliefStatus.next_reset_at) }}）
            </p>
          </div>
        </div>
        <button
          v-if="auth.reliefStatus.eligible"
          type="button"
          :disabled="auth.claimingRelief"
          class="btn btn-gold px-5 py-2.5 rounded-xl text-xs sm:text-sm font-black shrink-0 disabled:opacity-60"
          @click="handleClaimRelief"
        >
          {{ auth.claimingRelief ? '发放中…' : `立即领取 +${auth.reliefStatus.grant_amount.toLocaleString()}` }}
        </button>
      </section>

      <!-- Room list header + filter tabs + room ID quick jump -->
      <div class="flex flex-col lg:flex-row lg:items-end justify-between gap-3.5 mb-5">
        <div>
          <h2 class="text-xl font-bold text-white flex items-center gap-2">
            <span class="w-1.5 h-5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
            选择牌桌
          </h2>
          <p class="text-xs text-slate-400 mt-1">当前展示 {{ filteredRooms.length }} / {{ rooms.length }} 张牌桌</p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <!-- Room ID quick jump -->
          <form class="flex flex-col" @submit.prevent="handleJumpToRoom">
            <div class="flex items-center gap-1.5 bg-black/45 p-1 rounded-xl border border-amber-400/25 focus-within:border-amber-400/70 transition-colors">
              <span class="pl-2 text-xs font-mono font-bold text-amber-300/80 select-none">#</span>
              <input
                v-model="jumpRoomInput"
                type="text"
                inputmode="numeric"
                maxlength="10"
                placeholder="输入房间号直达"
                aria-label="房间号直达"
                class="w-28 sm:w-32 bg-transparent text-xs font-mono text-white placeholder-slate-500 focus:outline-none py-1"
                @input="jumpRoomError = ''"
              />
              <button
                type="submit"
                class="btn btn-gold px-2.5 py-1 rounded-lg text-[11px] font-black shrink-0"
              >
                直达 →
              </button>
            </div>
            <span v-if="jumpRoomError" class="text-[11px] text-rose-300 mt-1 pl-1">
              {{ jumpRoomError }}
            </span>
          </form>

          <!-- Filter pills -->
          <div class="flex flex-wrap items-center gap-1.5 bg-black/40 p-1 rounded-xl border border-white/10 text-xs">
            <button
              class="px-3 py-1.5 rounded-lg font-semibold transition-all"
              :class="roomFilter === 'all' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-white'"
              @click="roomFilter = 'all'"
            >
              全部 ({{ rooms.length }})
            </button>
            <button
              class="px-3 py-1.5 rounded-lg font-semibold transition-all"
              :class="roomFilter === 'open_dealer' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-white'"
              @click="roomFilter = 'open_dealer'"
            >
              可抢庄 ({{ openDealerRoomsCount }})
            </button>
            <button
              class="px-3 py-1.5 rounded-lg font-semibold transition-all"
              :class="roomFilter === 'waiting' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-white'"
              @click="roomFilter = 'waiting'"
            >
              等待开局 ({{ rooms.length - playingRoomsCount }})
            </button>
            <button
              class="px-3 py-1.5 rounded-lg font-semibold transition-all"
              :class="roomFilter === 'playing' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-white'"
              @click="roomFilter = 'playing'"
            >
              激战中 ({{ playingRoomsCount }})
            </button>
            <button
              class="px-3 py-1.5 rounded-lg font-semibold transition-all"
              :class="roomFilter === 'private' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-white'"
              @click="roomFilter = 'private'"
            >
              🔒 私密房 ({{ privateRoomsCount }})
            </button>
          </div>
        </div>
      </div>

      <Transition name="fade">
        <div
          v-if="lobbyToast"
          class="mb-4 px-4 py-3 rounded-xl border text-xs font-semibold flex items-center justify-between gap-2"
          :class="
            lobbyToast.kind === 'success'
              ? 'bg-emerald-950/70 border-emerald-400/45 text-emerald-100'
              : 'bg-rose-950/60 border-rose-700/60 text-rose-200'
          "
        >
          <span>{{ lobbyToast.kind === 'success' ? '✦' : '⚠️' }} {{ lobbyToast.text }}</span>
          <button type="button" class="opacity-70 hover:opacity-100" @click="lobbyToast = null">✕</button>
        </div>
      </Transition>

      <Transition name="fade">
        <div
          v-if="loadError"
          class="mb-4 px-4 py-3 rounded-xl bg-rose-950/60 border border-rose-700/60 text-rose-200 text-xs flex items-center justify-between gap-2"
        >
          <span>⚠️ {{ loadError }}</span>
          <button class="underline font-semibold" @click="loadRooms">重试</button>
        </div>
      </Transition>

      <!-- Skeletons -->
      <div v-if="!loaded" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
        <div v-for="i in 3" :key="i" class="h-72 rounded-3xl glass-panel overflow-hidden relative">
          <div class="absolute inset-0 bg-[linear-gradient(110deg,transparent_30%,rgba(255,255,255,0.06)_50%,transparent_70%)] bg-[length:200%_100%] animate-shimmer" />
        </div>
      </div>

      <div
        v-else-if="filteredRooms.length === 0 && !loadError"
        class="glass-panel rounded-3xl py-16 flex flex-col items-center gap-3 text-slate-400"
      >
        <span class="text-5xl opacity-60">🃏</span>
        <span>{{ rooms.length === 0 ? '暂无牌桌，创建一张开始游戏吧！' : '当前筛选条件下暂无符合的牌桌' }}</span>
        <button
          v-if="roomFilter !== 'all'"
          class="btn btn-ghost px-4 py-1.5 rounded-xl text-xs font-semibold mt-1"
          @click="roomFilter = 'all'"
        >
          查看全部牌桌
        </button>
      </div>

      <TransitionGroup v-else tag="div" name="list" appear class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
        <div
          v-for="(room, idx) in filteredRooms"
          :key="room.id"
          class="group relative glass-panel rounded-3xl p-5 flex flex-col justify-between gap-4 transition-all duration-300 hover:-translate-y-1.5 hover:border-amber-400/55 hover:shadow-[0_20px_50px_-12px_rgba(251,191,36,0.28)] overflow-hidden"
          :class="room.is_private ? '!border-amber-400/30' : ''"
          :style="{ '--i': idx }"
        >
          <!-- Hover top gold highlight -->
          <div class="pointer-events-none absolute inset-x-8 top-0 h-px bg-gradient-to-r from-transparent via-amber-300/60 to-transparent opacity-0 group-hover:opacity-100 transition-opacity duration-300" />

          <div>
            <div class="flex items-start justify-between gap-2 mb-4">
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2 min-w-0">
                  <h3 class="font-bold text-lg text-white truncate group-hover:text-amber-200 transition-colors">{{ room.name }}</h3>
                  <span
                    class="inline-flex items-center px-2 py-0.5 rounded-full bg-white/5 border border-white/15 text-[11px] font-mono font-bold text-amber-200/90 shrink-0"
                  >
                    #{{ room.id }}
                  </span>
                </div>
                <div class="flex items-center flex-wrap gap-1.5 mt-1.5">
                  <span
                    v-if="room.is_private"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-gradient-to-r from-amber-500/20 via-amber-400/15 to-yellow-600/20 text-amber-200 border border-amber-400/45 shadow-[0_0_12px_rgba(251,191,36,0.18)]"
                  >
                    <span>🔒</span>
                    <span>私密房</span>
                  </span>
                  <span
                    v-if="room.is_private && room.created_by === auth.user?.id"
                    class="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-500/15 text-emerald-200 border border-emerald-400/30"
                  >
                    房主免密
                  </span>
                  <span v-else-if="!room.is_private" class="text-[11px] text-slate-500 font-mono">
                    公开牌桌
                  </span>
                </div>
              </div>
              <span
                class="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold border shrink-0"
                :class="phaseInfo(room.phase).cls"
              >
                <span class="relative flex w-1.5 h-1.5">
                  <span
                    v-if="room.phase !== 'WAITING'"
                    class="absolute inline-flex w-full h-full rounded-full opacity-75 animate-ping"
                    :class="phaseInfo(room.phase).dot"
                  />
                  <span class="relative inline-flex w-1.5 h-1.5 rounded-full" :class="phaseInfo(room.phase).dot" />
                </span>
                {{ phaseInfo(room.phase).text }}
              </span>
            </div>

            <!-- Mini table preview -->
            <div class="relative h-24 mx-3 mb-5">
              <div class="absolute inset-x-2 inset-y-1 rounded-[50%] felt-table border-[5px] border-[#4a2a12] ring-1 ring-amber-400/35 shadow-lg" />
              <!-- Dealer -->
              <span
                class="absolute left-1/2 -top-1 -translate-x-1/2 w-6 h-6 rounded-full flex items-center justify-center text-[11px] ring-2 transition-all duration-300"
                :class="room.has_dealer ? 'bg-gradient-to-br from-amber-300 to-amber-600 ring-amber-200/70 shadow-lg shadow-amber-500/40' : 'bg-slate-800/90 ring-slate-600 text-slate-500'"
                :title="room.has_dealer ? `庄家：${room.dealer_nickname}` : '庄家空缺'"
              >
                {{ room.has_dealer ? '👑' : '·' }}
              </span>
              <!-- Players -->
              <span
                v-for="(pos, si) in MINI_SEATS.slice(0, room.max_players)"
                :key="si"
                class="absolute w-4 h-4 -ml-2 -mt-2 rounded-full ring-2 transition-all duration-300"
                :class="si < room.player_count ? 'bg-gradient-to-br from-emerald-300 to-emerald-600 ring-emerald-200/50 shadow-md shadow-emerald-500/40' : 'bg-slate-900/80 ring-slate-600/60'"
                :style="{ left: `${pos.left}%`, top: `${pos.top}%` }"
              />
              <span class="absolute inset-0 flex items-center justify-center text-[10px] font-bold tracking-widest text-amber-100/35">
                {{ (room.has_dealer ? 1 : 0) + room.player_count }} / 7
              </span>
            </div>

            <div class="space-y-2 text-xs text-slate-300 bg-black/25 border border-white/5 rounded-2xl p-3">
              <div class="flex justify-between">
                <span class="text-slate-400">底注范围 (Ante)</span>
                <span class="font-mono font-semibold text-white">{{ room.min_ante }} ~ {{ room.max_ante }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-400">上庄门槛</span>
                <span class="font-mono font-semibold text-amber-300">≥ {{ room.dealer_min_chips.toLocaleString() }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-400">单手赔付封顶</span>
                <span class="font-mono font-semibold" :class="room.max_loss_per_round != null ? 'text-rose-300' : 'text-slate-400'">
                  {{ room.max_loss_per_round != null ? `${room.max_loss_per_round.toLocaleString()} / 手` : '不限（按庄家余额）' }}
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-400">下注限时</span>
                <span class="font-mono font-semibold text-sky-300">{{ room.betting_timeout_seconds }} 秒</span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-400">当前庄家</span>
                <span class="font-semibold" :class="room.has_dealer ? 'text-amber-300' : 'text-emerald-300/80'">
                  {{ room.has_dealer ? room.dealer_nickname : '空缺（可抢庄）' }}
                </span>
              </div>
              <div class="pt-1">
                <div class="flex justify-between mb-1">
                  <span class="text-slate-400">闲家人数</span>
                  <span class="font-mono font-semibold text-emerald-300">{{ room.player_count }} / {{ room.max_players }}</span>
                </div>
                <div class="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                  <div
                    class="h-full rounded-full bg-gradient-to-r from-emerald-500 to-emerald-300 transition-all duration-700"
                    :style="{ width: `${(room.player_count / Math.max(room.max_players, 1)) * 100}%` }"
                  />
                </div>
              </div>
            </div>
          </div>

          <div class="flex items-center gap-2">
            <button
              v-if="auth.isGuest && room.created_by !== auth.user?.id"
              type="button"
              class="btn btn-ghost flex-1 py-2.5 rounded-xl font-bold text-xs sm:text-sm border border-amber-400/35 text-amber-200 hover:bg-amber-500/15"
              @click="openUpgradeModal"
            >
              🔒 正式账号可入场 · 升级解锁 →
            </button>
            <button
              v-else
              class="btn flex-1 py-2.5 rounded-xl font-black text-sm"
              :class="room.is_private && !hasLocalAccess(room) ? 'btn-gold' : 'btn-emerald'"
              @click="router.push({ name: 'room', params: { id: room.id } })"
            >
              {{
                auth.isGuest && room.created_by === auth.user?.id
                  ? '🤖 进入我的 AI 练习桌 →'
                  : room.is_private
                    ? hasLocalAccess(room)
                      ? '🔓 进入私密桌 →'
                      : '🔒 输入密码进入 →'
                    : '进入牌桌 →'
              }}
            </button>
            <button
              v-if="!auth.isGuest"
              type="button"
              class="btn btn-ghost px-3 py-2.5 rounded-xl text-xs font-semibold shrink-0 inline-flex items-center gap-1 text-amber-200/90 hover:text-amber-100"
              title="一键复制邀请文案"
              @click="handleShareRoomCard(room)"
            >
              <svg class="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="18" cy="5" r="3" />
                <circle cx="6" cy="12" r="3" />
                <circle cx="18" cy="19" r="3" />
                <line x1="8.59" y1="13.51" x2="15.42" y2="17.49" />
                <line x1="15.41" y1="6.51" x2="8.59" y2="10.49" />
              </svg>
              <span>邀请</span>
            </button>
            <button
              v-if="room.created_by === auth.user?.id"
              type="button"
              :disabled="deletingRoomId === room.id"
              class="btn btn-danger-ghost px-3 py-2.5 rounded-xl text-xs font-semibold shrink-0 inline-flex items-center justify-center disabled:opacity-50"
              title="解散此自建房间"
              @click="requestDeleteOwnedRoom(room)"
            >
              <span v-if="deletingRoomId === room.id">…</span>
              <svg v-else class="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <polyline points="3 6 5 6 21 6" />
                <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                <path d="M10 11v6" />
                <path d="M14 11v6" />
                <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
              </svg>
            </button>
          </div>
        </div>
      </TransitionGroup>
    </main>

    <!-- AI Single-Player Practice Modal -->
    <Transition name="modal">
      <div
        v-if="showPracticeModal"
        class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="showPracticeModal = false"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6 space-y-4">
          <div>
            <h3 class="text-lg font-display font-black text-gold-gradient">🤖 AI 单人练习桌</h3>
            <p class="text-xs text-slate-400 mt-1">
              系统将为你配置专属私密练习房与 AI 荷官，进房自动入座 3 秒发牌（不打扰公开大厅）。
            </p>
          </div>

          <div class="space-y-3">
            <div>
              <label class="block text-xs font-semibold text-slate-300 mb-1.5">选择底注档位</label>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  class="p-3 rounded-xl border text-left transition-all"
                  :class="
                    practiceLevel === 'rookie'
                      ? 'bg-amber-500/20 border-amber-400/70 text-amber-100'
                      : 'bg-black/30 border-white/10 text-slate-300 hover:border-white/25'
                  "
                  @click="practiceLevel = 'rookie'"
                >
                  <div class="text-xs font-extrabold">新手体验档</div>
                  <div class="text-[11px] font-mono text-amber-300 mt-0.5">Ante 10 ~ 100</div>
                </button>
                <button
                  type="button"
                  class="p-3 rounded-xl border text-left transition-all"
                  :class="
                    practiceLevel === 'standard'
                      ? 'bg-amber-500/20 border-amber-400/70 text-amber-100'
                      : 'bg-black/30 border-white/10 text-slate-300 hover:border-white/25'
                  "
                  @click="practiceLevel = 'standard'"
                >
                  <div class="text-xs font-extrabold">标准竞技档</div>
                  <div class="text-[11px] font-mono text-amber-300 mt-0.5">Ante 50 ~ 500</div>
                </button>
              </div>
            </div>

            <div>
              <label class="block text-xs font-semibold text-slate-300 mb-1.5">
                同桌陪练 AI 牌手数（含不同轻量人格）
              </label>
              <div class="grid grid-cols-4 gap-2">
                <button
                  v-for="cnt in [0, 1, 2, 3]"
                  :key="cnt"
                  type="button"
                  class="py-2 rounded-xl border text-xs font-bold transition-all"
                  :class="
                    practiceBots === cnt
                      ? 'bg-cyan-500/20 border-cyan-400/70 text-cyan-100'
                      : 'bg-black/30 border-white/10 text-slate-300 hover:border-white/25'
                  "
                  @click="practiceBots = cnt"
                >
                  {{ cnt === 0 ? '单挑荷官' : `${cnt} 位 AI` }}
                </button>
              </div>
            </div>
          </div>

          <div class="flex justify-end gap-2 pt-2">
            <button type="button" class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold" @click="showPracticeModal = false">
              取消
            </button>
            <button
              type="button"
              :disabled="startingPractice"
              class="btn btn-gold px-5 py-2 rounded-xl text-xs font-black disabled:opacity-60"
              @click="handleStartPractice"
            >
              {{ startingPractice ? '准备练习桌中...' : '立即开始练习 →' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>

    <!-- Upgrade Guest Account Modal -->
    <Transition name="modal">
      <div
        v-if="showUpgradeModal"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="showUpgradeModal = false"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6">
          <h3 class="text-lg font-display font-black text-gold-gradient">✨ 升级为正式账号</h3>
          <p class="text-xs text-slate-400 mt-1 mb-4 leading-relaxed">
            注册正式用户名和密码后，将为你开启全新正式账号并统一发放
            <strong class="text-amber-300 font-mono">10,000</strong>
            正式筹码（试玩沙盒筹码与练习记录不带入正式服），解锁全部公开/私密牌桌与每日救济金。
          </p>
          <form class="space-y-3.5" @submit.prevent="handleUpgradeGuest">
            <div>
              <label class="block text-xs text-slate-300 mb-1">正式用户名（3~30 位字母/数字/下划线）</label>
              <input v-model="upgradeUsername" required minlength="3" maxlength="30" placeholder="例如 poker_pro" class="input-field px-3 py-2" />
            </div>
            <div>
              <label class="block text-xs text-slate-300 mb-1">牌桌昵称</label>
              <input v-model="upgradeNickname" required maxlength="30" placeholder="展示昵称" class="input-field px-3 py-2" />
            </div>
            <div>
              <label class="block text-xs text-slate-300 mb-1">登录密码（至少 8 位，含字母与数字）</label>
              <input v-model="upgradePassword" type="password" required minlength="8" maxlength="64" placeholder="设置安全密码" class="input-field px-3 py-2" />
            </div>
            <div>
              <label class="block text-xs text-slate-300 mb-1">确认密码</label>
              <input v-model="upgradeConfirm" type="password" required minlength="8" maxlength="64" placeholder="再次输入密码" class="input-field px-3 py-2" />
            </div>
            <CaptchaField
              ref="upgradeCaptchaRef"
              v-model="upgradeCaptchaCode"
              :fetch-fn="fetchUpgradeCaptcha"
              :disabled="upgrading"
              input-id="upgrade-captcha-code"
              @update:captcha-id="(id) => (upgradeCaptchaId = id)"
              @enabled-change="(en) => (upgradeCaptchaEnabled = en)"
            />
            <p v-if="upgradeError" class="text-xs text-rose-300 bg-rose-950/60 border border-rose-700/60 rounded-xl px-3 py-2">
              ⚠️ {{ upgradeError }}
            </p>
            <div class="flex justify-end gap-2 pt-2">
              <button type="button" class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold" @click="showUpgradeModal = false">
                稍后再说
              </button>
              <button type="submit" :disabled="upgrading" class="btn btn-gold px-5 py-2 rounded-xl text-xs font-black disabled:opacity-60">
                {{ upgrading ? '绑定中...' : '确认绑定正式账号' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Transition>

    <!-- Create Room Modal -->
    <Transition name="modal">
      <div
        v-if="showCreateModal"
        class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="closeCreateModal"
      >
        <div class="modal-panel glass-panel gold-border rounded-3xl max-w-md w-full p-6">
          <h3 class="text-lg font-display font-black text-gold-gradient mb-4">创建加勒比扑克房间</h3>
          <form class="space-y-4" @submit.prevent="handleCreateRoom">
            <div>
              <label class="block text-xs text-slate-300 mb-1.5">房间名称</label>
              <input
                v-model="newRoomName"
                required
                minlength="2"
                maxlength="60"
                placeholder="例如：好友私密桌"
                class="input-field px-3 py-2"
              />
            </div>
            <div class="grid grid-cols-2 gap-3">
              <div>
                <label class="block text-xs text-slate-300 mb-1.5">最小底注</label>
                <input v-model.number="newMinAnte" type="number" min="1" required class="input-field px-3 py-2 font-mono" />
              </div>
              <div>
                <label class="block text-xs text-slate-300 mb-1.5">最大底注</label>
                <input v-model.number="newMaxAnte" type="number" min="1" required class="input-field px-3 py-2 font-mono" />
              </div>
            </div>
            <div class="grid grid-cols-2 gap-3 items-end">
              <div>
                <label class="block text-xs text-slate-300 mb-1.5 whitespace-nowrap">上庄门槛（≥ 10×底注）</label>
                <input
                  v-model.number="newDealerMinChips"
                  type="number"
                  min="100"
                  required
                  class="input-field px-3 py-2 font-mono"
                  @input="createError = ''"
                />
              </div>
              <div>
                <label class="block text-xs text-slate-300 mb-1.5 whitespace-nowrap">下注时间（5~120 秒）</label>
                <input
                  v-model.number="newBettingTimeoutSeconds"
                  type="number"
                  min="5"
                  max="120"
                  step="1"
                  required
                  class="input-field px-3 py-2 font-mono"
                  @input="createError = ''"
                />
              </div>
            </div>
            <p class="-mt-2 text-[11px] text-slate-400">
              注：自建房间若空置无人超过 10 分钟将自动解散。
            </p>
            <div>
              <div class="flex items-center justify-between mb-1.5">
                <label class="block text-xs text-slate-300">单手赔付封顶（每人每局最高可赢，可选）</label>
                <span class="text-[11px] text-slate-400">闲家单局最多输 {{ (Number(newMaxAnte || 0) * 3).toLocaleString() }}</span>
              </div>
              <input
                v-model="newMaxLossPerRound"
                type="number"
                :min="newMaxAnte"
                step="1"
                placeholder="留空表示不限制（仅按庄家余额爆仓封顶）"
                class="input-field px-3 py-2 font-mono"
                @input="createError = ''"
              />
              <p class="mt-1 text-[11px] text-slate-400">
                采用欧美单手封顶：每位赢家盈利各自封顶（6 闲全赢最多赔 6×封顶，同时受庄家余额爆仓保护）
              </p>
            </div>

            <!-- Private Room Toggle & Password -->
            <div class="rounded-2xl bg-black/35 border border-amber-400/20 p-3.5 space-y-3">
              <div class="flex items-center justify-between gap-3">
                <div>
                  <p class="text-xs font-bold text-amber-200 flex items-center gap-1.5">
                    <span>🔒</span>
                    <span>私密房间（需密码进入）</span>
                  </p>
                  <p class="text-[11px] text-slate-400 mt-0.5">开启后其他玩家需输入口令观战或入座，房主本人免密</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  :aria-checked="newRoomIsPrivate"
                  class="relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border transition-colors duration-200 focus:outline-none"
                  :class="newRoomIsPrivate ? 'bg-amber-500/85 border-amber-300' : 'bg-slate-800 border-slate-600'"
                  @click="newRoomIsPrivate = !newRoomIsPrivate; createError = ''"
                >
                  <span
                    class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow transition duration-200"
                    :class="newRoomIsPrivate ? 'translate-x-5' : 'translate-x-0'"
                  />
                </button>
              </div>

              <Transition name="swap">
                <div v-if="newRoomIsPrivate" class="space-y-2 pt-1 border-t border-white/10">
                  <div class="flex items-center justify-between gap-2">
                    <label class="text-xs text-slate-300 font-semibold">房间密码（4~32 位，禁止空格）</label>
                    <button
                      type="button"
                      class="px-2.5 py-1 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 border border-amber-400/40 text-[11px] font-bold text-amber-200 transition-colors"
                      @click="generateRandomPasscode"
                    >
                      🎲 随机 6 位口令
                    </button>
                  </div>
                  <div class="relative">
                    <input
                      v-model="newRoomPassword"
                      :type="showNewRoomPassword ? 'text' : 'password'"
                      :required="newRoomIsPrivate"
                      minlength="4"
                      maxlength="32"
                      autocomplete="off"
                      placeholder="输入 4~32 位房间密码（不含空格）"
                      class="input-field pl-3 pr-10 py-2 font-mono tracking-wider"
                      @input="createError = ''"
                    />
                    <button
                      type="button"
                      class="absolute right-2.5 top-1/2 -translate-y-1/2 px-1.5 py-1 text-xs text-slate-400 hover:text-amber-200 transition-colors"
                      :title="showNewRoomPassword ? '隐藏密码' : '显示密码'"
                      @click="showNewRoomPassword = !showNewRoomPassword"
                    >
                      {{ showNewRoomPassword ? '🙈' : '👁️' }}
                    </button>
                  </div>
                  <p class="text-[11px] text-slate-400">
                    创建后会自动为您免密进入牌桌，可在顶栏一键复制邀请链接分享给朋友
                  </p>
                </div>
              </Transition>
            </div>

            <div
              v-if="createError"
              class="text-xs text-rose-300 bg-rose-950/60 border border-rose-700/60 rounded-xl px-3 py-2 animate-shake"
            >
              {{ createError }}
            </div>
            <div class="flex justify-end gap-2 pt-2">
              <button type="button" class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold" @click="closeCreateModal">
                取消
              </button>
              <button type="submit" :disabled="creating" class="btn btn-gold px-5 py-2 rounded-xl text-xs font-black disabled:opacity-60">
                {{ creating ? '创建中...' : '确认创建并进入' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Transition>

    <!-- Custom Confirm Delete Room Modal -->
    <Transition name="modal">
      <div
        v-if="pendingDeleteRoom"
        class="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        @click.self="pendingDeleteRoom = null"
      >
        <div class="modal-panel glass-panel border border-rose-500/45 rounded-3xl max-w-sm w-full p-6 space-y-4 shadow-2xl shadow-black/80">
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
              <h3 class="text-base font-display font-black text-white">确认解散房间</h3>
              <p class="text-xs text-slate-300 mt-1 leading-relaxed">
                确定永久解散房间
                <span class="font-mono text-amber-200 font-bold">#{{ pendingDeleteRoom.id }}</span>
                「<span class="text-white font-semibold">{{ pendingDeleteRoom.name }}</span>」吗？仅空闲无人房间可解散，解散后无法恢复。
              </p>
            </div>
          </div>
          <div class="flex justify-end gap-2 pt-1">
            <button
              type="button"
              :disabled="deletingRoomId !== null"
              class="btn btn-ghost px-4 py-2 rounded-xl text-xs font-semibold disabled:opacity-50"
              @click="pendingDeleteRoom = null"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="deletingRoomId !== null"
              class="btn px-4 py-2 rounded-xl text-xs font-black bg-gradient-to-r from-rose-600 to-rose-500 hover:from-rose-500 hover:to-rose-400 text-white border border-rose-300/40 disabled:opacity-50"
              @click="confirmDeleteOwnedRoom"
            >
              {{ deletingRoomId !== null ? '解散中...' : '确认解散' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </div>
</template>
