import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { WS_BASE_PATH, clearRoomToken, getRoomToken } from '../api/client'
import router, { sanitizeRedirectPath } from '../router'
import type {
  OtherRoomSeatConflict,
  PlayerSettlementInfo,
  RoomStatePayload,
  RoundResultBanner,
  RoundResultCapDetail,
  RoundSettlementInfo,
  SessionRoundRecord,
  ShowdownPace,
  ShowdownPresentation,
  TableEventCategory,
  TableEventLog,
  TableReactionEvent,
} from '../types/game'
import { analyzeHand, isFullHouseOrHigherCategory, resolveHandCategory } from '../utils/handSort'
import { soundEngine } from '../utils/sound'
import { useAuthStore } from './auth'

const MAX_EVENT_LOGS = 80
const MAX_SESSION_ROUNDS = 30
const AUTO_SORT_STORAGE_KEY = 'caribbean_poker_auto_sort'
const SHOWDOWN_PACE_STORAGE_KEY = 'caribbean_poker_showdown_pace'
const DEALER_POV_STORAGE_KEY = 'caribbean_poker_dealer_pov'
const ROOM_SESSION_STORAGE_PREFIX = 'caribbean_poker_room_session:'

interface PersistedRoomSession {
  eventLogs: TableEventLog[]
  sessionRounds: SessionRoundRecord[]
  lastSettlementSnapshot: RoundSettlementInfo | null
  lastSettlementRoundSeq: number | null
  lastLoggedRoundId: number | null
  seatNicknames: Record<number, string>
  dealerNicknameSnapshot: string
  savedAt: number
}

function isAllPlayersFolded(settled: RoundSettlementInfo): boolean {
  return (
    settled.players.length > 0 &&
    settled.players.every(
      (p) => p.action === 'fold' || p.action === 'timeout_fold' || p.result_code === 'fold'
    )
  )
}

function nowTimeLabel() {
  const d = new Date()
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  const ss = String(d.getSeconds()).padStart(2, '0')
  return `${hh}:${mm}:${ss}`
}

function createIdleShowdown(): ShowdownPresentation {
  return {
    active: false,
    roundId: null,
    stage: 'idle',
    dealerRevealedCount: 0,
    dealerFifthSuspense: false,
    dealerSorted: false,
    qualifyRevealed: false,
    dealerResultRevealed: false,
    dealerDisplayChips: null,
    losersCollected: false,
    activeSeatNo: null,
    revealedSeats: {},
    revealedCardsSeats: {},
    playerDisplayChips: {},
    stageNotice: null,
    bigHandTier: 'none',
    chipFlow: null,
  }
}

function getHandTier(handRankZh: string): 'normal' | 'medium' | 'mega' {
  const cat = resolveHandCategory(handRankZh)
  if (cat === 'royal_flush' || cat === 'straight_flush' || cat === 'four_of_a_kind') {
    return 'mega'
  }
  if (cat === 'full_house' || cat === 'flush' || cat === 'straight' || cat === 'three_of_a_kind') {
    return 'medium'
  }
  if (
    handRankZh.includes('皇家同花顺') ||
    handRankZh.includes('同花顺') ||
    handRankZh.includes('四条')
  ) {
    return 'mega'
  }
  if (
    handRankZh.includes('葫芦') ||
    handRankZh.includes('同花') ||
    handRankZh.includes('顺子') ||
    handRankZh.includes('三条')
  ) {
    return 'medium'
  }
  return 'normal'
}

function isFullHouseOrHigherHand(handRankZh: string, cards?: readonly string[]): boolean {
  const analyzedCat = cards && cards.length === 5 ? analyzeHand(cards).category : null
  const cat = analyzedCat ?? resolveHandCategory(handRankZh)
  return isFullHouseOrHigherCategory(cat)
}

function resolveCapReason(settled: RoundSettlementInfo): 'hand_limit' | 'bankroll' | 'both' | null {
  if ((settled.hand_capped && settled.bankroll_capped) || settled.cap_reason === 'both') {
    return 'both'
  }
  if (settled.hand_capped || settled.cap_reason === 'hand_limit') {
    return 'hand_limit'
  }
  if (settled.bankroll_capped || settled.cap_reason === 'bankroll') {
    return 'bankroll'
  }
  if (settled.dealer_capped) {
    return 'bankroll'
  }
  return null
}

/** Detect whether the dealer's 5th card deserves extra suspense (big player hand or A/K draw). */
function shouldPlayExtraSuspense(settled: RoundSettlementInfo): boolean {
  const hasBigPlayerHand = settled.players.some(
    (p) => p.action === 'call' && (getHandTier(p.hand_rank_zh) === 'mega' || p.hand_rank_zh.includes('葫芦'))
  )
  if (hasBigPlayerHand || settled.dealer_capped) return true

  const firstFour = settled.dealer_cards.slice(0, 4)
  if (firstFour.length < 4) return false
  const ranks = firstFour.map((c) => c[0]?.toUpperCase())
  const hasPairInFirstFour = new Set(ranks).size < ranks.length
  const hasA = ranks.includes('A')
  const hasK = ranks.includes('K')
  // Suspenseful when first 4 cards aren't qualified yet, and holding A or K waiting on 5th card
  return !hasPairInFirstFour && (hasA !== hasK)
}

export const useTableStore = defineStore('table', () => {
  const state = ref<RoomStatePayload | null>(null)
  const connected = ref(false)
  const errorToast = ref<string | null>(null)
  const remainingSeconds = ref<number>(0)
  const muted = ref(soundEngine.isMuted())
  const volume = ref(soundEngine.getVolume())
  const autoSort = ref(localStorage.getItem(AUTO_SORT_STORAGE_KEY) !== 'false')
  const showdownPace = ref<ShowdownPace>(
    localStorage.getItem(SHOWDOWN_PACE_STORAGE_KEY) === 'fast' ? 'fast' : 'standard'
  )
  const dealerFirstPerson = ref(localStorage.getItem(DEALER_POV_STORAGE_KEY) !== 'false')
  const showdown = ref<ShowdownPresentation>(createIdleShowdown())
  const roundResult = ref<RoundResultBanner | null>(null)
  const roomAccessRequired = ref(false)
  const roomAccessError = ref<string | null>(null)
  const otherRoomSeatConflict = ref<OtherRoomSeatConflict | null>(null)
  const transferringSeat = ref(false)
  const pendingAction = ref<string | null>(null)
  const seatReactions = ref<Record<string, TableReactionEvent>>({})
  const reactionCooldown = ref(false)

  // Live room feed & session analytics
  const eventLogs = ref<TableEventLog[]>([])
  const sessionRounds = ref<SessionRoundRecord[]>([])
  const lastSettlementSnapshot = ref<RoundSettlementInfo | null>(null)
  const lastSettlementRoundSeq = ref<number | null>(null)
  const seatNicknames = ref<Record<number, string>>({})
  const dealerNicknameSnapshot = ref<string>('庄家')

  let eventSeq = 0
  let resultSeq = 0
  let chipFlowSeq = 0
  let lastLoggedRoundId: number | null = null
  let resultShowTimer: number | null = null
  let resultHideTimer: number | null = null
  let pendingActionTimer: number | null = null
  let reactionCooldownTimer: number | null = null
  const reactionBubbleTimers: Record<string, number> = {}

  // Showdown choreography runtime tracking
  let showdownTimers: number[] = []
  let activeShowdownRunId = 0
  let pendingSettlementData: RoundSettlementInfo | null = null
  let playedPersonalPayoutSoundRoundId: number | null = null

  let ws: WebSocket | null = null
  let currentRoomId: number | null = null
  let currentRoomToken: string | null = null
  let manualClose = false
  let reconnectAttempts = 0
  let reconnectTimer: number | null = null
  let pingTimer: number | null = null
  let tickTimer: number | null = null
  let serverOffsetMs = 0
  let errorClearTimer: number | null = null
  let prevState: RoomStatePayload | null = null

  const authStore = useAuthStore()

  function roomSessionStorageKey(roomId: number): string {
    return `${ROOM_SESSION_STORAGE_PREFIX}${authStore.user?.id ?? 'anon'}:${roomId}`
  }

  function persistRoomSession() {
    if (!currentRoomId || typeof sessionStorage === 'undefined') return
    try {
      const payload: PersistedRoomSession = {
        eventLogs: eventLogs.value.slice(0, MAX_EVENT_LOGS),
        sessionRounds: sessionRounds.value.slice(-MAX_SESSION_ROUNDS),
        lastSettlementSnapshot: lastSettlementSnapshot.value,
        lastSettlementRoundSeq: lastSettlementRoundSeq.value,
        lastLoggedRoundId,
        seatNicknames: seatNicknames.value,
        dealerNicknameSnapshot: dealerNicknameSnapshot.value,
        savedAt: Date.now(),
      }
      sessionStorage.setItem(roomSessionStorageKey(currentRoomId), JSON.stringify(payload))
    } catch {
      // Ignore storage quota errors
    }
  }

  function restoreRoomSession(roomId: number) {
    if (typeof sessionStorage === 'undefined') return
    try {
      const raw = sessionStorage.getItem(roomSessionStorageKey(roomId))
      if (!raw) return
      const parsed = JSON.parse(raw) as Partial<PersistedRoomSession>
      // Expire stale cached sessions older than 6 hours
      if (typeof parsed.savedAt === 'number' && Date.now() - parsed.savedAt > 6 * 3600 * 1000) {
        sessionStorage.removeItem(roomSessionStorageKey(roomId))
        return
      }
      if (Array.isArray(parsed.eventLogs)) {
        eventLogs.value = parsed.eventLogs.slice(0, MAX_EVENT_LOGS)
        eventSeq = eventLogs.value.reduce((maxId, item) => Math.max(maxId, item.id || 0), eventSeq)
      }
      if (Array.isArray(parsed.sessionRounds)) {
        sessionRounds.value = parsed.sessionRounds.slice(-MAX_SESSION_ROUNDS)
      }
      if (parsed.lastSettlementSnapshot) {
        lastSettlementSnapshot.value = parsed.lastSettlementSnapshot
      }
      if (typeof parsed.lastSettlementRoundSeq === 'number') {
        lastSettlementRoundSeq.value = parsed.lastSettlementRoundSeq
      }
      if (typeof parsed.lastLoggedRoundId === 'number') {
        lastLoggedRoundId = parsed.lastLoggedRoundId
      }
      if (parsed.seatNicknames && typeof parsed.seatNicknames === 'object') {
        seatNicknames.value = parsed.seatNicknames
      }
      if (typeof parsed.dealerNicknameSnapshot === 'string' && parsed.dealerNicknameSnapshot) {
        dealerNicknameSnapshot.value = parsed.dealerNicknameSnapshot
      }
    } catch {
      // Ignore corrupt storage
    }
  }

  function sanitizeWaitingNotice(raw: RoomStatePayload): string {
    if (connected.value && raw.phase === 'WAITING' && raw.notice.includes('已断线')) {
      const myNick = authStore.user?.nickname
      const myOnline =
        (raw.my_role === 'dealer' && Boolean(raw.dealer?.online)) ||
        (raw.my_role === 'player' &&
          raw.my_seat_no != null &&
          Boolean(raw.players[raw.my_seat_no - 1]?.online))
      if (myNick && myOnline && raw.notice.includes(myNick)) {
        return raw.my_role === 'dealer'
          ? `庄家 ${myNick} 已重连回到牌桌`
          : `${myNick} 已重连回到牌桌，请点击准备`
      }
    }
    return raw.notice
  }

  /**
   * Presentation-masked room state: during active SHOWDOWN choreography (before `summary`),
   * progressively unveils dealer cards, seat cards, chip balances, and notice text so nothing
   * spoils the outcome before the animated reveal reaches that step.
   */
  const displayState = computed<RoomStatePayload | null>(() => {
    const raw = state.value
    if (!raw) return null
    const pres = showdown.value
    if (raw.phase !== 'SHOWDOWN' || !pres.active || pres.stage === 'summary') {
      const cleanNotice = sanitizeWaitingNotice(raw)
      return cleanNotice === raw.notice ? raw : { ...raw, notice: cleanNotice }
    }

    const myUid = authStore.user?.id ?? null

    const maskedDealer = raw.dealer
      ? {
          ...raw.dealer,
          chips: pres.dealerDisplayChips ?? raw.dealer.chips,
          cards: raw.dealer.cards.map((card, idx) =>
            idx < pres.dealerRevealedCount ? card : null
          ),
        }
      : null

    const maskedPlayers = raw.players.map((seat) => {
      if (!seat) return null
      const isSelf = myUid !== null && seat.user_id === myUid
      const chips =
        pres.playerDisplayChips[seat.seat_no] !== undefined
          ? pres.playerDisplayChips[seat.seat_no]
          : seat.chips
      const shouldShowCards = isSelf || Boolean(pres.revealedCardsSeats[seat.seat_no])
      const cards = shouldShowCards
        ? seat.cards
        : seat.cards.length > 0
          ? seat.cards.map(() => null)
          : []
      return {
        ...seat,
        chips,
        cards,
      }
    })

    const maskedSettlement =
      pres.qualifyRevealed && raw.last_settlement
        ? pres.dealerResultRevealed
          ? raw.last_settlement
          : {
              ...raw.last_settlement,
              dealer_capped: false,
              cap_reason: null,
            }
        : null

    return {
      ...raw,
      notice: pres.stageNotice ?? raw.notice,
      dealer: maskedDealer,
      players: maskedPlayers,
      last_settlement: maskedSettlement,
    }
  })

  const isShowdownAnimating = computed(
    () =>
      state.value?.phase === 'SHOWDOWN' &&
      showdown.value.active &&
      showdown.value.stage !== 'summary'
  )

  const myPlayerSeat = computed(() => {
    const s = displayState.value
    if (!s || s.my_role !== 'player' || !s.my_seat_no) {
      return null
    }
    return s.players[s.my_seat_no - 1] ?? null
  })

  const totalTablePot = computed(() => {
    if (!state.value) return 0
    return state.value.players.reduce((sum, p) => {
      if (!p || !p.in_round) return sum
      return sum + p.ante + p.bet
    }, 0)
  })

  const totalAntePot = computed(() => {
    if (!state.value) return 0
    return state.value.players.reduce((sum, p) => {
      if (!p || !p.in_round) return sum
      return sum + p.ante
    }, 0)
  })

  const occupiedPlayerCount = computed(() => {
    if (!state.value) return 0
    return state.value.players.filter((p) => p !== null).length
  })

  const botPlayerSeatNos = computed(() => {
    if (!state.value) return [] as number[]
    return state.value.players
      .filter((p): p is NonNullable<typeof p> => Boolean(p && p.is_bot && !p.leave_after_round))
      .map((p) => p.seat_no)
  })

  const sessionNetProfit = computed(() =>
    sessionRounds.value.reduce((acc, r) => acc + r.netProfit, 0)
  )

  const sessionWins = computed(() =>
    sessionRounds.value.filter((r) => r.netProfit > 0).length
  )

  const sessionWinRate = computed(() => {
    const total = sessionRounds.value.length
    if (total === 0) return null
    return Math.round((sessionWins.value / total) * 100)
  })

  function pushEvent(
    category: TableEventCategory,
    text: string,
    roundSeq?: number,
    highlight?: TableEventLog['highlight']
  ) {
    eventSeq += 1
    const entry: TableEventLog = {
      id: eventSeq,
      roundSeq: roundSeq ?? state.value?.round_seq ?? 0,
      time: nowTimeLabel(),
      category,
      text,
      highlight,
    }
    eventLogs.value = [entry, ...eventLogs.value].slice(0, MAX_EVENT_LOGS)
    persistRoomSession()
  }

  function clearEventLogs() {
    eventLogs.value = []
    persistRoomSession()
  }

  function captureNicknames(payload: RoomStatePayload) {
    if (payload.dealer) {
      dealerNicknameSnapshot.value = payload.dealer.nickname
      seatNicknames.value[payload.dealer.user_id] = payload.dealer.nickname
    }
    for (const p of payload.players) {
      if (p) {
        seatNicknames.value[p.user_id] = p.nickname
      }
    }
  }

  function syncAuthChipsFromPayload(payload: RoomStatePayload) {
    if (payload.my_role === 'dealer' && payload.dealer) {
      authStore.syncChips(payload.dealer.chips)
    } else if (payload.my_role === 'player' && payload.my_seat_no) {
      const seat = payload.players[payload.my_seat_no - 1]
      if (seat) authStore.syncChips(seat.chips)
    }
  }

  function diffRoomEvents(prev: RoomStatePayload | null, next: RoomStatePayload) {
    const seq = next.round_seq
    if (!prev) {
      const text =
        eventLogs.value.length > 0
          ? `已重连回到房间「${next.room_name}」`
          : `已进入房间「${next.room_name}」`
      pushEvent('system', text, seq, 'info')
      return
    }

    // Dealer changes
    if (!prev.dealer && next.dealer) {
      pushEvent(
        'seat',
        `${next.dealer.is_bot ? 'AI 荷官 ' : ''}${next.dealer.nickname} 坐镇庄家席`,
        seq,
        'info'
      )
    } else if (prev.dealer && !next.dealer) {
      pushEvent('seat', `${prev.dealer.nickname} 已离开庄家席`, seq)
    } else if (prev.dealer && next.dealer && prev.dealer.user_id !== next.dealer.user_id) {
      pushEvent('seat', `庄家变更为 ${next.dealer.nickname}`, seq, 'info')
    }

    // Player seat join / leave / ante / action changes
    for (let i = 0; i < next.players.length; i++) {
      const oldP = prev.players[i] ?? null
      const newP = next.players[i] ?? null
      const seatNo = i + 1

      if (!oldP && newP) {
        pushEvent(
          'seat',
          `${newP.is_bot ? 'AI ' : ''}${newP.nickname} 入座 #${seatNo} 号位`,
          seq
        )
      } else if (oldP && !newP) {
        pushEvent('seat', `${oldP.nickname} 离开 #${seatNo} 号位`, seq)
      } else if (oldP && newP && oldP.user_id !== newP.user_id) {
        pushEvent('seat', `${newP.nickname} 接替入座 #${seatNo} 号位`, seq)
      } else if (oldP && newP) {
        if (oldP.ante === 0 && newP.ante > 0) {
          pushEvent('bet', `#${seatNo} ${newP.nickname} 下底注 ${newP.ante.toLocaleString()}`, seq)
        }
        if (oldP.action === null && newP.action !== null) {
          if (newP.action === 'call') {
            pushEvent(
              'action',
              `#${seatNo} ${newP.nickname} 跟注加注 +${newP.bet.toLocaleString()}`,
              seq,
              'info'
            )
          } else if (newP.action === 'fold') {
            pushEvent('action', `#${seatNo} ${newP.nickname} 选择弃牌`, seq)
          } else if (newP.action === 'timeout_fold') {
            pushEvent('action', `#${seatNo} ${newP.nickname} 超时自动弃牌`, seq, 'warn')
          }
        }
      }
    }

    // Phase transitions
    if (prev.phase !== next.phase) {
      if (next.phase === 'BETTING') {
        pushEvent('phase', `第 ${seq} 局开始 · 进入底注阶段`, seq, 'info')
      } else if (next.phase === 'ACTION') {
        pushEvent('phase', `发牌完毕 · 闲家看牌决策（加注或弃牌）`, seq, 'info')
      } else if (next.phase === 'SHOWDOWN') {
        pushEvent('phase', `买定离手 · 庄家亮牌摊牌`, seq, 'info')
      }
    }
  }

  function recordSettlement(settled: RoundSettlementInfo) {
    lastSettlementSnapshot.value = settled
    const seq = state.value?.round_seq ?? settled.round_id
    if (state.value?.round_seq) {
      lastSettlementRoundSeq.value = state.value.round_seq
    }
    if (lastLoggedRoundId === settled.round_id) {
      persistRoomSession()
      return
    }
    lastLoggedRoundId = settled.round_id

    const allFolded = isAllPlayersFolded(settled)
    const qualText = allFolded
      ? '全员弃牌，庄家直接收池'
      : settled.dealer_qualified
        ? '够格'
        : '不够格（退加注）'
    const dealerName = seatNicknames.value[settled.dealer_user_id] || dealerNicknameSnapshot.value
    pushEvent(
      'settle',
      `摊牌：庄家 ${dealerName} 亮出【${settled.dealer_hand_rank_zh}】· ${qualText}（${settled.dealer_net_profit >= 0 ? '+' : ''}${settled.dealer_net_profit.toLocaleString()}）`,
      seq,
      settled.dealer_capped ? 'warn' : 'info'
    )

    if (settled.dealer_capped) {
      const capReason = resolveCapReason(settled)
      if (capReason === 'both') {
        pushEvent('settle', `⚠️ 同时触发房间单手封顶与庄家爆仓封顶，剩余筹码按比例分配`, seq, 'warn')
      } else if (capReason === 'hand_limit') {
        pushEvent('settle', `⚠️ 触发房间单手封顶，单手纯利按上限结算`, seq, 'warn')
      } else {
        pushEvent('settle', `⚠️ 触发庄家爆仓封顶保护，剩余筹码按比例分配`, seq, 'warn')
      }
    }

    const winners = settled.players.filter((p) => p.net_profit > 0)
    if (winners.length > 0) {
      const summary = winners
        .map((w) => {
          const name = seatNicknames.value[w.user_id] || `#${w.seat_no}`
          return `${name}(${w.hand_rank_zh} +${w.net_profit.toLocaleString()})`
        })
        .join('、')
      pushEvent('settle', `本局赢家：${summary}`, seq, 'win')
    }

    // Track current user's personal session stats
    const uid = authStore.user?.id
    if (!uid) return
    if (settled.dealer_user_id === uid) {
      const rec: SessionRoundRecord = {
        roundId: settled.round_id,
        roundSeq: seq,
        role: 'dealer',
        handRank: settled.dealer_hand_rank_zh,
        netProfit: settled.dealer_net_profit,
        resultCode:
          settled.dealer_net_profit > 0
            ? 'dealer_win'
            : settled.dealer_net_profit < 0
              ? 'player_win'
              : 'push',
        dealerQualified: settled.dealer_qualified,
        dealerCapped: settled.dealer_capped,
        timestamp: nowTimeLabel(),
      }
      sessionRounds.value = [...sessionRounds.value, rec].slice(-MAX_SESSION_ROUNDS)
    } else {
      const mine = settled.players.find((p) => p.user_id === uid)
      if (mine) {
        const rec: SessionRoundRecord = {
          roundId: settled.round_id,
          roundSeq: seq,
          role: 'player',
          handRank: mine.hand_rank_zh,
          netProfit: mine.net_profit,
          resultCode: mine.result_code,
          dealerQualified: settled.dealer_qualified,
          dealerCapped: settled.dealer_capped,
          timestamp: nowTimeLabel(),
        }
        sessionRounds.value = [...sessionRounds.value, rec].slice(-MAX_SESSION_ROUNDS)
      }
    }
    persistRoomSession()
  }

  /* ============================================================
   * Five-Act Showdown Choreography Sequencer
   * ============================================================ */
  function clearShowdownTimers() {
    for (const id of showdownTimers) {
      window.clearTimeout(id)
    }
    showdownTimers = []
  }

  function scheduleShowdownStep(runId: number, delayMs: number, fn: () => void) {
    const id = window.setTimeout(() => {
      if (runId !== activeShowdownRunId) return
      fn()
    }, delayMs)
    showdownTimers.push(id)
  }

  function resetShowdownPresentation() {
    activeShowdownRunId += 1
    clearShowdownTimers()
    pendingSettlementData = null
    playedPersonalPayoutSoundRoundId = null
    showdown.value = createIdleShowdown()
  }

  function triggerPersonalSummaryBanner(settled: RoundSettlementInfo, playSound: boolean) {
    const uid = authStore.user?.id
    if (!uid) return

    const capReason = resolveCapReason(settled)

    if (settled.dealer_user_id === uid) {
      const kind: RoundResultBanner['kind'] =
        settled.dealer_net_profit > 0 ? 'win' : settled.dealer_net_profit < 0 ? 'lose' : 'push'

      let tier: 'normal' | 'medium' | 'mega' = 'normal'
      if (settled.dealer_net_profit > 0) {
        const sweptCalledCount = settled.players.filter((p) => p.result_code === 'dealer_win').length
        const noPlayerWon = !settled.players.some((p) => p.net_profit > 0)
        const sweptThreePlus = sweptCalledCount >= 3 && noPlayerWon
        const significantProfit = Math.max(
          (state.value?.rules.max_ante ?? 200) * 3,
          Math.round((state.value?.rules.dealer_min_chips ?? 2000) * 0.25)
        )
        if (sweptThreePlus || settled.dealer_net_profit >= significantProfit) {
          tier = 'medium'
        }
      }

      if (playSound) {
        const bannerSoundKey = `banner:${settled.round_id}:dealer`
        if (settled.dealer_net_profit > 0) {
          if (tier === 'medium') soundEngine.playPayout('medium', bannerSoundKey)
          else soundEngine.playWin(bannerSoundKey)
        } else if (settled.dealer_net_profit < 0) {
          soundEngine.playLose(bannerSoundKey)
        }
      }

      const capSuffix = settled.dealer_capped
        ? capReason === 'both'
          ? ' · 触发单手+爆仓封顶'
          : capReason === 'hand_limit'
            ? ' · 触发单手封顶'
            : ' · 爆仓封顶'
        : ''

      let capDetail: RoundResultCapDetail | undefined
      if (settled.dealer_capped && capReason) {
        const totalExpected =
          settled.total_expected_profit ??
          settled.players.reduce((sum, p) => sum + Math.max(0, p.expected_profit), 0)
        const totalPaid =
          settled.total_paid_profit ??
          settled.players.reduce((sum, p) => sum + Math.max(0, p.actual_profit), 0)
        if (totalExpected > totalPaid) {
          capDetail = {
            reason: capReason,
            expected: totalExpected,
            actual: totalPaid,
            dealerPool:
              capReason === 'bankroll' || capReason === 'both'
                ? settled.dealer_payout_pool
                : undefined,
          }
        }
      }

      const title =
        kind === 'win'
          ? tier === 'medium'
            ? '庄家大胜！'
            : '坐庄获胜'
          : kind === 'push'
            ? '坐庄持平'
            : '坐庄失利'

      const allFolded = isAllPlayersFolded(settled)
      showResultNow({
        kind,
        amount: settled.dealer_net_profit,
        title: allFolded ? '全员弃牌 · 庄家收池' : title,
        subtitle: allFolded
          ? `庄家 ${settled.dealer_hand_rank_zh} · 所有闲家均已弃牌，直接收取底注`
          : `庄家 ${settled.dealer_hand_rank_zh}${settled.dealer_qualified ? '' : '（不够格）'}${capSuffix}`,
        tier,
        capDetail,
      })
      return
    }

    const mine = settled.players.find((p) => p.user_id === uid)
    if (!mine) return

    // Fold / timeout fold: neutral tone, no failure sound
    if (mine.result_code === 'fold' || mine.action === 'fold' || mine.action === 'timeout_fold') {
      const isTimeoutFold = mine.action === 'timeout_fold'
      showResultNow({
        kind: 'fold',
        amount: mine.net_profit,
        title: isTimeoutFold ? '超时自动弃牌' : '已弃牌止损',
        subtitle: isTimeoutFold
          ? `${mine.hand_rank_zh} · 决策超时自动弃牌，仅损失底注`
          : `${mine.hand_rank_zh} · 已主动弃牌止损，仅损失底注`,
        tier: 'normal',
      })
      return
    }

    // Build transparent cap bill when expected profit exceeded actual paid profit
    let capDetail: RoundResultCapDetail | undefined
    if (mine.expected_profit > mine.actual_profit) {
      const reason = capReason ?? 'bankroll'
      capDetail = {
        reason,
        expected: mine.expected_profit,
        actual: mine.actual_profit,
        dealerPool:
          reason === 'bankroll' || reason === 'both' ? settled.dealer_payout_pool : undefined,
      }
    }

    // Dealer not qualified: always normal tier, amber neutral tone, ordinary chip sound only
    if (mine.result_code === 'dealer_not_qualified') {
      if (playSound) {
        soundEngine.playChip(`banner:${settled.round_id}:not_qual:${mine.seat_no}`)
      }
      const missedBigHand = isFullHouseOrHigherHand(mine.hand_rank_zh, mine.cards)
      showResultNow({
        kind: 'not_qualified_win',
        amount: mine.net_profit,
        title: missedBigHand ? '庄家不够格 · 遗憾仅赢底注' : '庄家不够格 · 赢取底注',
        subtitle: `${mine.hand_rank_zh} · 庄家不够格，底注 1:1 赔付、加注退还`,
        tier: 'normal',
        capDetail,
      })
      return
    }

    const kind: RoundResultBanner['kind'] =
      mine.net_profit > 0 ? 'win' : mine.net_profit < 0 ? 'lose' : 'push'
    const tier: 'normal' | 'medium' | 'mega' =
      mine.result_code === 'player_win' && mine.net_profit > 0
        ? getHandTier(mine.hand_rank_zh)
        : 'normal'

    if (playSound) {
      const bannerSoundKey = `banner:${settled.round_id}:player:${mine.seat_no}`
      if (mine.net_profit > 0) {
        if (tier === 'mega') soundEngine.playPayout('mega', bannerSoundKey)
        else if (tier === 'medium') soundEngine.playPayout('medium', bannerSoundKey)
        else soundEngine.playWin(bannerSoundKey)
      } else if (mine.net_profit < 0) {
        soundEngine.playLose(bannerSoundKey)
      }
    }

    const resultText: Record<string, string> = {
      player_win: `击败庄家【${settled.dealer_hand_rank_zh}】`,
      dealer_win: `庄家【${settled.dealer_hand_rank_zh}】胜出`,
      push: '与庄家牌型相同，本金退还',
    }
    const title =
      kind === 'win'
        ? tier === 'mega'
          ? '史诗大捷！'
          : tier === 'medium'
            ? '大胜！'
            : '恭喜获胜'
        : kind === 'push'
          ? '平局'
          : '惜败'

    showResultNow({
      kind,
      amount: mine.net_profit,
      title,
      subtitle: `${mine.hand_rank_zh} · ${resultText[mine.result_code] ?? ''}`,
      tier,
      capDetail,
    })
  }

  function finalizeShowdown(settled: RoundSettlementInfo, options: { playBannerSound?: boolean; showBanner?: boolean } = {}) {
    const { playBannerSound = true, showBanner = true } = options
    clearShowdownTimers()

    const revealedSeats: Record<number, boolean> = {}
    const revealedCardsSeats: Record<number, boolean> = {}
    const playerDisplayChips: Record<number, number> = {}
    const raw = state.value
    let highestTier: 'none' | 'medium' | 'mega' = 'none'

    for (const p of settled.players) {
      revealedSeats[p.seat_no] = true
      if (p.action === 'call') {
        revealedCardsSeats[p.seat_no] = true
      }
      const seat = raw?.players[p.seat_no - 1]
      if (seat) {
        playerDisplayChips[p.seat_no] = seat.chips
      }
      if (p.result_code === 'player_win' && p.net_profit > 0) {
        const tier = getHandTier(p.hand_rank_zh)
        if (tier === 'mega') highestTier = 'mega'
        else if (tier === 'medium' && highestTier === 'none') highestTier = 'medium'
      }
    }

    showdown.value = {
      active: true,
      roundId: settled.round_id,
      stage: 'summary',
      dealerRevealedCount: settled.dealer_cards.length || 5,
      dealerFifthSuspense: false,
      dealerSorted: true,
      qualifyRevealed: true,
      dealerResultRevealed: true,
      dealerDisplayChips: settled.dealer_chips_after,
      losersCollected: true,
      activeSeatNo: null,
      revealedSeats,
      revealedCardsSeats,
      playerDisplayChips,
      stageNotice: null,
      bigHandTier: highestTier,
      chipFlow: null,
    }

    if (raw) {
      syncAuthChipsFromPayload(raw)
    }
    recordSettlement(settled)

    if (showBanner) {
      triggerPersonalSummaryBanner(settled, playBannerSound)
    }
  }

  function skipShowdown() {
    if (!isShowdownAnimating.value) return
    const settled = pendingSettlementData ?? state.value?.last_settlement
    if (!settled) {
      resetShowdownPresentation()
      return
    }
    activeShowdownRunId += 1
    const alreadyPlayedSelf = playedPersonalPayoutSoundRoundId === settled.round_id
    finalizeShowdown(settled, { playBannerSound: !alreadyPlayedSelf, showBanner: true })
  }

  function startShowdownSequence(
    payload: RoomStatePayload,
    settled: RoundSettlementInfo,
    isMidJoin: boolean
  ) {
    // Already choreographing or finished this exact round
    if (showdown.value.active && showdown.value.roundId === settled.round_id) {
      return
    }

    pendingSettlementData = settled
    playedPersonalPayoutSoundRoundId = null
    clearResultTimers()
    roundResult.value = null

    const pace = showdownPace.value
    const estServerNow = (Date.now() + serverOffsetMs) / 1000
    const remainingMs = payload.deadline_ts ? Math.max(0, (payload.deadline_ts - estServerNow) * 1000) : 9000
    const minNeededMs = pace === 'fast' ? 1400 : 3200

    // Mid-round refresh/reconnect or insufficient time left: skip animation to avoid stale replay
    if (isMidJoin || remainingMs < minNeededMs) {
      activeShowdownRunId += 1
      finalizeShowdown(settled, { playBannerSound: !isMidJoin, showBanner: !isMidJoin })
      return
    }

    activeShowdownRunId += 1
    const runId = activeShowdownRunId
    clearShowdownTimers()

    const scale = pace === 'fast' ? 0.38 : 1
    const ms = (base: number) => Math.max(80, Math.round(base * scale))
    const myUid = authStore.user?.id ?? null

    // Derive exact pre-settlement chip balances (exact even if intermediate ACTION frame was coalesced)
    const dealerChipsAfter = settled.dealer_chips_after
    const dealerChipsBefore = settled.dealer_chips_before ?? (dealerChipsAfter - settled.dealer_net_profit)

    const foldedPlayers = settled.players
      .filter((p) => p.result_code === 'fold')
      .sort((a, b) => a.seat_no - b.seat_no)
    const collectedFromFolds = foldedPlayers.reduce((sum, p) => sum + p.ante, 0)

    const calledLosers = settled.players
      .filter((p) => p.result_code === 'dealer_win')
      .sort((a, b) => a.seat_no - b.seat_no)

    const showdownTargets = settled.players
      .filter((p) => p.result_code !== 'fold' && p.result_code !== 'dealer_win')
      .sort((a, b) => a.seat_no - b.seat_no)

    // Fixed per-player comparison duration: 2.5s in standard mode (no total-budget compression)
    const perPlayerCompareMs = ms(2500)

    const initialPlayerChips: Record<number, number> = {}
    const finalPlayerChips: Record<number, number> = {}
    for (const p of settled.players) {
      const seat = payload.players[p.seat_no - 1]
      const after = seat ? seat.chips : 0
      finalPlayerChips[p.seat_no] = after
      initialPlayerChips[p.seat_no] = Math.max(0, after - p.total_return)
    }

    // Freeze own top-bar balance at pre-settlement chips until own seat/dealer settles
    if (myUid !== null) {
      if (settled.dealer_user_id === myUid) {
        authStore.syncChips(dealerChipsBefore)
      } else {
        const myP = settled.players.find((p) => p.user_id === myUid)
        if (myP && initialPlayerChips[myP.seat_no] !== undefined) {
          authStore.syncChips(initialPlayerChips[myP.seat_no])
        }
      }
    }

    // Act 0: Lock bets ("买定离手")
    showdown.value = {
      active: true,
      roundId: settled.round_id,
      stage: 'lock',
      dealerRevealedCount: 1,
      dealerFifthSuspense: false,
      dealerSorted: false,
      qualifyRevealed: false,
      dealerResultRevealed: false,
      dealerDisplayChips: dealerChipsBefore,
      losersCollected: false,
      activeSeatNo: null,
      revealedSeats: {},
      revealedCardsSeats: {},
      playerDisplayChips: { ...initialPlayerChips },
      stageNotice: '买定离手 · 庄家准备亮出底牌…',
      bigHandTier: 'none',
      chipFlow: null,
    }

    let t = ms(340)

    // Act 1: Staggered dealer card reveal (cards #2, #3, #4, then suspenseful #5)
    for (let count = 2; count <= 4; count++) {
      const revealedNow = count
      scheduleShowdownStep(runId, t, () => {
        showdown.value = {
          ...showdown.value,
          stage: 'reveal',
          dealerRevealedCount: revealedNow,
          stageNotice: `庄家正在开牌 (${revealedNow}/5)…`,
        }
        soundEngine.playCardFlip(false, `flip:${settled.round_id}:${revealedNow}`)
      })
      t += ms(320)
    }

    // 5th card suspense beat
    const extraSuspense = pace === 'standard' && shouldPlayExtraSuspense(settled)
    scheduleShowdownStep(runId, t, () => {
      showdown.value = {
        ...showdown.value,
        stage: 'reveal',
        dealerFifthSuspense: true,
        stageNotice: extraSuspense ? '关键第五张 · 庄家能否够格…' : '正在翻开最后一张暗牌…',
      }
      if (pace === 'standard') {
        soundEngine.playSuspenseTick(`suspense:${settled.round_id}`)
      }
    })
    t += extraSuspense ? ms(700) : ms(440)

    // Reveal 5th card
    scheduleShowdownStep(runId, t, () => {
      showdown.value = {
        ...showdown.value,
        stage: 'reveal',
        dealerRevealedCount: 5,
        dealerFifthSuspense: false,
        stageNotice: '庄家五张底牌已全部亮出',
      }
      soundEngine.playCardFlip(true, `flip:${settled.round_id}:5`)
    })
    t += ms(280)

    // Act 2: Qualification verdict stamp + dealer card auto-sort
    const allFoldedInAct2 = isAllPlayersFolded(settled)
    scheduleShowdownStep(runId, t, () => {
      showdown.value = {
        ...showdown.value,
        stage: 'qualify',
        dealerSorted: true,
        qualifyRevealed: true,
        stageNotice: allFoldedInAct2
          ? `所有闲家均已弃牌 · 庄家直接收池`
          : settled.dealer_qualified
            ? `庄家亮出【${settled.dealer_hand_rank_zh}】· 够格！开始逐席比牌`
            : `庄家【${settled.dealer_hand_rank_zh}】不够格 (< A-K) · 底注 1:1 赔付、加注退还`,
      }
      soundEngine.playQualify(allFoldedInAct2 || settled.dealer_qualified, `qualify:${settled.round_id}`)
    })
    t += ms(760)

    // Act 3a: Collect folded players' antes first (folded hands do not compare against dealer)
    let runningDealerChips = dealerChipsBefore
    if (foldedPlayers.length > 0 && collectedFromFolds > 0) {
      const chipsAfterFolds = runningDealerChips + collectedFromFolds
      runningDealerChips = chipsAfterFolds
      scheduleShowdownStep(runId, t, () => {
        const nextRevealedSeats = { ...showdown.value.revealedSeats }
        for (const fp of foldedPlayers) {
          nextRevealedSeats[fp.seat_no] = true
        }
        chipFlowSeq += 1
        showdown.value = {
          ...showdown.value,
          stage: 'collect',
          losersCollected: calledLosers.length === 0,
          dealerDisplayChips: chipsAfterFolds,
          revealedSeats: nextRevealedSeats,
          stageNotice: `先收 ${foldedPlayers.length} 席弃牌底注入庄家池 +${collectedFromFolds.toLocaleString()}`,
          chipFlow: {
            key: chipFlowSeq,
            direction: 'to-dealer',
            label: `先收 ${foldedPlayers.length} 席弃牌底注`,
            amount: collectedFromFolds,
          },
        }
        if (myUid !== null && settled.dealer_user_id === myUid) {
          authStore.syncChips(chipsAfterFolds)
        }
        soundEngine.playCollectChips()
      })
      t += ms(550)
    }

    // Act 3b: Seat-by-seat comparison (fixed 2.5s each) for called losers first so dealer pool builds up before payouts
    for (const lp of calledLosers) {
      const lostWager = lp.ante + lp.bet
      const nextDealerChips = runningDealerChips + lostWager
      runningDealerChips = nextDealerChips
      const seatPlayer: PlayerSettlementInfo = lp

      scheduleShowdownStep(runId, t, () => {
        const seatName = seatNicknames.value[seatPlayer.user_id] || `#${seatPlayer.seat_no}`
        chipFlowSeq += 1
        showdown.value = {
          ...showdown.value,
          stage: 'collect',
          activeSeatNo: seatPlayer.seat_no,
          dealerDisplayChips: nextDealerChips,
          revealedSeats: {
            ...showdown.value.revealedSeats,
            [seatPlayer.seat_no]: true,
          },
          revealedCardsSeats: {
            ...showdown.value.revealedCardsSeats,
            [seatPlayer.seat_no]: true,
          },
          stageNotice: `比牌：#${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】不敌庄家，收筹 +${lostWager.toLocaleString()}`,
          chipFlow: {
            key: chipFlowSeq,
            direction: 'to-dealer',
            label: `#${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】不敌庄家`,
            amount: lostWager,
            seatNo: seatPlayer.seat_no,
          },
        }
        if (myUid !== null && settled.dealer_user_id === myUid) {
          authStore.syncChips(nextDealerChips)
        }
        soundEngine.playCollectChips()
      })
      t += perPlayerCompareMs
    }

    if (calledLosers.length > 0 || foldedPlayers.length === 0) {
      scheduleShowdownStep(runId, t, () => {
        showdown.value = {
          ...showdown.value,
          losersCollected: true,
        }
      })
    }

    // Act 3c: Seat-by-seat comparison & payout (fixed 2.5s each) for winning / pushing called players
    for (const p of showdownTargets) {
      const nextDealerChips = Math.max(0, runningDealerChips - p.actual_profit)
      runningDealerChips = nextDealerChips
      const seatPlayer: PlayerSettlementInfo = p

      scheduleShowdownStep(runId, t, () => {
        const seatName = seatNicknames.value[seatPlayer.user_id] || `#${seatPlayer.seat_no}`
        const isNotQualified = seatPlayer.result_code === 'dealer_not_qualified'
        const tier: 'normal' | 'medium' | 'mega' =
          !isNotQualified && seatPlayer.net_profit > 0 ? getHandTier(seatPlayer.hand_rank_zh) : 'normal'
        const nextBigHand =
          !isNotQualified && tier === 'mega'
            ? 'mega'
            : !isNotQualified && tier === 'medium' && showdown.value.bigHandTier === 'none'
              ? 'medium'
              : showdown.value.bigHandTier

        const nextPlayerChips = {
          ...showdown.value.playerDisplayChips,
          [seatPlayer.seat_no]: finalPlayerChips[seatPlayer.seat_no] ?? 0,
        }

        chipFlowSeq += 1
        const flowLabel =
          seatPlayer.result_code === 'push'
            ? `#${seatPlayer.seat_no} ${seatName} 平局退还本金`
            : isNotQualified
              ? `赔付 #${seatPlayer.seat_no} ${seatName} 底注 1:1`
              : `赔付 #${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】`

        const noticeText =
          seatPlayer.result_code === 'push'
            ? `比牌：#${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】与庄家平局，退还本金`
            : isNotQualified
              ? `庄家不够格：#${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】底注 1:1 赔付 +${seatPlayer.net_profit.toLocaleString()}，加注退还`
              : `比牌：#${seatPlayer.seat_no} ${seatName}【${seatPlayer.hand_rank_zh}】胜出，净赢 +${seatPlayer.net_profit.toLocaleString()}`

        showdown.value = {
          ...showdown.value,
          stage: 'payout',
          activeSeatNo: seatPlayer.seat_no,
          dealerDisplayChips: nextDealerChips,
          revealedSeats: {
            ...showdown.value.revealedSeats,
            [seatPlayer.seat_no]: true,
          },
          revealedCardsSeats: {
            ...showdown.value.revealedCardsSeats,
            [seatPlayer.seat_no]: true,
          },
          playerDisplayChips: nextPlayerChips,
          stageNotice: noticeText,
          bigHandTier: nextBigHand,
          chipFlow:
            seatPlayer.total_return > 0
              ? {
                  key: chipFlowSeq,
                  direction: 'to-player',
                  label: flowLabel,
                  amount: seatPlayer.actual_profit > 0 ? seatPlayer.actual_profit : seatPlayer.total_return,
                  seatNo: seatPlayer.seat_no,
                  tier,
                }
              : null,
        }

        if (myUid !== null) {
          if (settled.dealer_user_id === myUid) {
            authStore.syncChips(nextDealerChips)
          } else if (seatPlayer.user_id === myUid) {
            authStore.syncChips(finalPlayerChips[seatPlayer.seat_no] ?? 0)
          }
        }

        if (isNotQualified || seatPlayer.net_profit <= 0) {
          soundEngine.playChip(`payout:${settled.round_id}:${seatPlayer.seat_no}`)
        } else {
          soundEngine.playPayout(tier, `payout:${settled.round_id}:${seatPlayer.seat_no}`)
        }
        if (myUid !== null && seatPlayer.user_id === myUid) {
          playedPersonalPayoutSoundRoundId = settled.round_id
        }
      })

      t += perPlayerCompareMs
    }

    // Optional short cap callout before final summary if capped
    if (settled.dealer_capped) {
      const resolvedCap = resolveCapReason(settled) ?? 'bankroll'
      const alertTone: 'hand_limit' | 'bankroll' = resolvedCap === 'hand_limit' ? 'hand_limit' : 'bankroll'
      scheduleShowdownStep(runId, t, () => {
        showdown.value = {
          ...showdown.value,
          dealerResultRevealed: true,
          dealerDisplayChips: dealerChipsAfter,
          activeSeatNo: null,
          stageNotice:
            resolvedCap === 'both'
              ? '同时触发单手封顶与庄家爆仓封顶：剩余筹码已按比例分配'
              : resolvedCap === 'hand_limit'
                ? '触发房间单手封顶：单手纯利按上限结算'
                : '庄家筹码耗尽触发爆仓封顶：剩余筹码已按比例分配',
        }
        soundEngine.playCapAlert(alertTone, `cap:${settled.round_id}`)
      })
      t += ms(420)
    }

    // Act 4: Final Summary & Personal Banner
    scheduleShowdownStep(runId, t, () => {
      const alreadyPlayedSelf = playedPersonalPayoutSoundRoundId === settled.round_id
      finalizeShowdown(settled, { playBannerSound: !alreadyPlayedSelf, showBanner: true })
    })
  }

  function showError(msg: string) {
    errorToast.value = msg
    if (errorClearTimer) window.clearTimeout(errorClearTimer)
    errorClearTimer = window.setTimeout(() => {
      errorToast.value = null
    }, 3500)
  }

  function toggleMute() {
    muted.value = soundEngine.toggleMute()
    volume.value = soundEngine.getVolume()
  }

  function setVolume(nextVolume: number, options: { preview?: boolean } = {}) {
    volume.value = soundEngine.setVolume(nextVolume, options)
    muted.value = soundEngine.isMuted()
  }

  function toggleAutoSort() {
    autoSort.value = !autoSort.value
    localStorage.setItem(AUTO_SORT_STORAGE_KEY, String(autoSort.value))
  }

  function toggleShowdownPace() {
    showdownPace.value = showdownPace.value === 'standard' ? 'fast' : 'standard'
    localStorage.setItem(SHOWDOWN_PACE_STORAGE_KEY, showdownPace.value)
  }

  function toggleDealerFirstPerson() {
    dealerFirstPerson.value = !dealerFirstPerson.value
    localStorage.setItem(DEALER_POV_STORAGE_KEY, String(dealerFirstPerson.value))
  }

  function clearResultTimers() {
    if (resultShowTimer) window.clearTimeout(resultShowTimer)
    if (resultHideTimer) window.clearTimeout(resultHideTimer)
    resultShowTimer = null
    resultHideTimer = null
  }

  /** Immediately show the non-blocking result banner once choreography finishes. */
  function showResultNow(params: {
    kind: RoundResultBanner['kind']
    amount: number
    title: string
    subtitle: string
    tier?: 'normal' | 'medium' | 'mega'
    capDetail?: RoundResultCapDetail
  }) {
    clearResultTimers()
    const tier = params.tier ?? 'normal'
    resultSeq += 1
    const id = resultSeq
    roundResult.value = {
      id,
      kind: params.kind,
      amount: params.amount,
      title: params.title,
      subtitle: params.subtitle,
      tier,
      capDetail: params.capDetail,
    }
    const duration = params.capDetail
      ? 5600
      : tier === 'mega'
        ? 5000
        : params.kind === 'win'
          ? 4200
          : 3600
    resultHideTimer = window.setTimeout(() => {
      if (roundResult.value?.id === id) roundResult.value = null
    }, duration)
  }

  function clearPendingAction() {
    if (pendingActionTimer !== null) {
      window.clearTimeout(pendingActionTimer)
      pendingActionTimer = null
    }
    pendingAction.value = null
  }

  function setPendingAction(actionKey: string) {
    if (pendingActionTimer !== null) {
      window.clearTimeout(pendingActionTimer)
    }
    pendingAction.value = actionKey
    pendingActionTimer = window.setTimeout(() => {
      pendingAction.value = null
      pendingActionTimer = null
    }, 3000)
  }

  function dismissResult() {
    clearResultTimers()
    roundResult.value = null
  }

  function updateCountdown() {
    const s = state.value
    if (!s?.deadline_ts) {
      remainingSeconds.value = 0
      return
    }
    const estServerNow = (Date.now() + serverOffsetMs) / 1000
    const nextRemaining = Math.max(0, Math.ceil(s.deadline_ts - estServerNow))
    remainingSeconds.value = nextRemaining

    // Final 5-second urgent countdown sound only when the current user has an active pending turn
    if (nextRemaining >= 1 && nextRemaining <= 5 && s.my_role === 'player' && s.my_seat_no) {
      const mySeat = s.players[s.my_seat_no - 1] ?? null
      const needsBet = s.phase === 'BETTING' && Boolean(mySeat?.in_round && mySeat.ante === 0)
      const needsAct =
        s.phase === 'ACTION' &&
        Boolean(mySeat?.in_round && mySeat.ante > 0 && mySeat.action === null)
      if (needsBet || needsAct) {
        soundEngine.playCountdownTick(
          nextRemaining,
          `countdown:${s.room_id}:${s.round_seq}:${s.phase}:${nextRemaining}`
        )
      }
    }
  }

  function startTimers() {
    stopTimers()
    pingTimer = window.setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'ping', payload: {} }))
      }
    }, 15000)
    tickTimer = window.setInterval(updateCountdown, 250)
  }

  function stopTimers() {
    if (pingTimer) window.clearInterval(pingTimer)
    if (tickTimer) window.clearInterval(tickTimer)
    pingTimer = null
    tickTimer = null
  }

  function connect(roomId: number, roomToken?: string | null) {
    disconnect()
    currentRoomId = roomId
    currentRoomToken = roomToken?.trim() || getRoomToken(roomId)
    muted.value = soundEngine.isMuted()
    volume.value = soundEngine.getVolume()
    restoreRoomSession(roomId)
    roomAccessRequired.value = false
    roomAccessError.value = null
    manualClose = false
    reconnectAttempts = 0
    openSocket()
  }

  function openSocket() {
    if (!currentRoomId || !authStore.token) return
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${protocol}//${window.location.host}${WS_BASE_PATH}/rooms/${currentRoomId}`
    const protocols = ['caribbean-poker', `bearer.${authStore.token}`]
    const activeRoomToken = (currentRoomToken || getRoomToken(currentRoomId))?.trim()
    if (activeRoomToken) {
      protocols.push(`room.${activeRoomToken}`)
    }
    const socket = new WebSocket(wsUrl, protocols)
    ws = socket

    socket.onopen = () => {
      if (socket !== ws) return
      connected.value = true
      reconnectAttempts = 0
      startTimers()
    }

    socket.onmessage = (event) => {
      if (socket !== ws) return
      try {
        const msg = JSON.parse(event.data)
        if (msg.type === 'room_state') {
          clearPendingAction()
          const payload = msg.payload as RoomStatePayload
          const wasFirstFrame = prevState === null
          serverOffsetMs = payload.server_now_ts * 1000 - Date.now()
          captureNicknames(payload)
          diffRoomEvents(prevState, payload)

          if (prevState && prevState.phase !== payload.phase) {
            if (payload.phase === 'ACTION') {
              soundEngine.playDeal(`deal:${payload.room_id}:${payload.round_seq}`)
            }
            if (prevState.phase === 'SHOWDOWN' && payload.phase !== 'SHOWDOWN') {
              // Ensure settlement logs/stats are recorded even if phase ended before animation finished
              if (pendingSettlementData) {
                recordSettlement(pendingSettlementData)
              }
              resetShowdownPresentation()
              dismissResult()
            }
          }

          prevState = payload
          state.value = payload
          updateCountdown()

          if (payload.phase === 'SHOWDOWN' && payload.last_settlement) {
            startShowdownSequence(payload, payload.last_settlement, wasFirstFrame)
          } else {
            if (payload.last_settlement) {
              const isNewerSnapshot = lastSettlementSnapshot.value?.round_id !== payload.last_settlement.round_id
              if (isNewerSnapshot || !lastSettlementSnapshot.value) {
                lastSettlementSnapshot.value = payload.last_settlement
                if (payload.round_seq > 0 && isNewerSnapshot) {
                  lastSettlementRoundSeq.value = payload.round_seq
                }
                persistRoomSession()
              }
            }
            if (payload.phase !== 'SHOWDOWN' && showdown.value.active) {
              resetShowdownPresentation()
            }
          }

          if (payload.my_role !== null) {
            otherRoomSeatConflict.value = null
            transferringSeat.value = false
          }

          // Sync user's latest balance only when not mid-choreography (prevents spoiling result early)
          if (!(payload.phase === 'SHOWDOWN' && showdown.value.active && showdown.value.stage !== 'summary')) {
            syncAuthChipsFromPayload(payload)
          }
        } else if (msg.type === 'round_settled') {
          const settled = msg.payload as RoundSettlementInfo
          if (state.value && state.value.phase === 'SHOWDOWN') {
            startShowdownSequence(state.value, settled, false)
          } else {
            recordSettlement(settled)
          }
        } else if (msg.type === 'table_reaction') {
          const ev = msg.payload as TableReactionEvent
          const key =
            ev.role === 'dealer'
              ? 'dealer'
              : ev.role === 'player' && ev.seat_no
                ? `seat:${ev.seat_no}`
                : 'spectator'
          if (reactionBubbleTimers[key]) {
            window.clearTimeout(reactionBubbleTimers[key])
          }
          seatReactions.value = {
            ...seatReactions.value,
            [key]: ev,
          }
          reactionBubbleTimers[key] = window.setTimeout(() => {
            const current = seatReactions.value[key]
            if (current && current.id === ev.id) {
              const next = { ...seatReactions.value }
              delete next[key]
              seatReactions.value = next
            }
            delete reactionBubbleTimers[key]
          }, 3200)
          pushEvent('system', `${ev.nickname}：${ev.emoji} ${ev.text}`, state.value?.round_seq)
        } else if (msg.type === 'error') {
          clearPendingAction()
          const code: string = msg.payload?.code || ''
          const errMsg = msg.payload?.message || '操作失败'
          transferringSeat.value = false
          if (
            (code === 'ALREADY_SEATED_OTHER_ROOM' || code === 'CANNOT_FORCE_LEAVE_OTHER_ROOM') &&
            typeof msg.payload?.other_room_id === 'number'
          ) {
            otherRoomSeatConflict.value = {
              code,
              message: errMsg,
              otherRoomId: msg.payload.other_room_id,
              otherRoomName:
                typeof msg.payload.other_room_name === 'string'
                  ? msg.payload.other_room_name
                  : `房间 #${msg.payload.other_room_id}`,
              otherRoomPhase:
                typeof msg.payload.other_room_phase === 'string'
                  ? msg.payload.other_room_phase
                  : 'WAITING',
              canForceLeave: Boolean(msg.payload.can_force_leave),
              targetAction: msg.payload.target_action === 'sit_dealer' ? 'sit_dealer' : 'sit_player',
              targetSeatNo:
                typeof msg.payload.target_seat_no === 'number' ? msg.payload.target_seat_no : null,
            }
            pushEvent('system', `提示：${errMsg}`, state.value?.round_seq, 'warn')
          } else {
            otherRoomSeatConflict.value = null
            showError(errMsg)
            pushEvent('system', `提示：${errMsg}`, state.value?.round_seq, 'warn')
          }
        }
      } catch {
        // Ignore malformed frame
      }
    }

    socket.onclose = (event) => {
      if (socket !== ws) return
      connected.value = false
      clearPendingAction()
      stopTimers()
      if (event.code === 4001) {
        disconnect()
        void authStore.logout({ notifyServer: false })
        const safeRedirect = sanitizeRedirectPath(router.currentRoute.value.fullPath)
        if (safeRedirect && safeRedirect !== '/') {
          void router.push({ name: 'auth', query: { redirect: safeRedirect } })
        } else {
          void router.push({ name: 'auth' })
        }
        return
      }
      if (event.code === 4003) {
        const kickReason = event.reason?.trim() || ''
        const isSessionRevoked =
          kickReason === 'User banned' ||
          kickReason === 'Token revoked' ||
          kickReason.includes('封禁') ||
          kickReason.includes('重置密码') ||
          kickReason.includes('凭证已失效')
        disconnect()
        if (isSessionRevoked) {
          const notice =
            kickReason === 'User banned'
              ? '账号已被管理员封禁'
              : kickReason === 'Token revoked'
                ? '登录凭证已失效，请重新登录'
                : kickReason
          void authStore.logout({ notifyServer: false })
          authStore.setSessionNotice(notice)
          void router.push({ name: 'auth' })
          return
        }
        showError(kickReason || '当前访问来源未被服务端允许，已断开牌桌连接')
        if (kickReason) {
          void router.push({ name: 'lobby' })
        }
        return
      }
      if (event.code === 4004) {
        disconnect()
        showError('房间不存在或已关闭')
        void router.push({ name: 'lobby' })
        return
      }
      if (event.code === 4005) {
        const closedRoomId = currentRoomId
        if (closedRoomId) {
          clearRoomToken(closedRoomId)
        }
        disconnect({ preserveAccessPrompt: true })
        roomAccessRequired.value = true
        roomAccessError.value = '该私密房间需要密码验证，或访问通行证已过期，请重新输入密码'
        return
      }
      if (event.code === 4008) {
        showError('操作过于频繁，连接已暂时断开，稍后自动重连')
        if (!manualClose && currentRoomId) {
          reconnectAttempts = Math.max(reconnectAttempts + 1, 2)
          reconnectTimer = window.setTimeout(openSocket, 4000)
        }
        return
      }
      if (!manualClose && currentRoomId) {
        const delay = Math.min(1000 * 2 ** reconnectAttempts, 8000)
        reconnectAttempts += 1
        reconnectTimer = window.setTimeout(openSocket, delay)
      }
    }
  }

  function disconnect(options: { preserveAccessPrompt?: boolean } = {}) {
    manualClose = true
    currentRoomId = null
    currentRoomToken = null
    prevState = null
    lastLoggedRoundId = null
    if (!options.preserveAccessPrompt) {
      roomAccessRequired.value = false
      roomAccessError.value = null
    }
    if (reconnectTimer) window.clearTimeout(reconnectTimer)
    reconnectTimer = null
    stopTimers()
    resetShowdownPresentation()
    const oldWs = ws
    ws = null
    if (oldWs) {
      oldWs.onopen = null
      oldWs.onmessage = null
      oldWs.onclose = null
      oldWs.onerror = null
      oldWs.close()
    }
    connected.value = false
    state.value = null
    eventLogs.value = []
    sessionRounds.value = []
    lastSettlementSnapshot.value = null
    lastSettlementRoundSeq.value = null
    seatNicknames.value = {}
    dealerNicknameSnapshot.value = '庄家'
    otherRoomSeatConflict.value = null
    transferringSeat.value = false
    for (const k of Object.keys(reactionBubbleTimers)) {
      window.clearTimeout(reactionBubbleTimers[k])
      delete reactionBubbleTimers[k]
    }
    if (reactionCooldownTimer) {
      window.clearTimeout(reactionCooldownTimer)
      reactionCooldownTimer = null
    }
    seatReactions.value = {}
    reactionCooldown.value = false
    clearPendingAction()
    dismissResult()
  }

  function dismissOtherRoomSeatConflict() {
    otherRoomSeatConflict.value = null
    transferringSeat.value = false
  }

  function confirmTransferSeat() {
    const conflict = otherRoomSeatConflict.value
    if (!conflict || !conflict.canForceLeave || transferringSeat.value) return
    transferringSeat.value = true
    let sent = false
    if (conflict.targetAction === 'sit_dealer') {
      sent = send('sit_dealer', { force_leave_other: true })
    } else if (conflict.targetSeatNo !== null) {
      sent = send('sit_player', { seat_no: conflict.targetSeatNo, force_leave_other: true })
    }
    if (!sent) {
      transferringSeat.value = false
    }
  }

  function send(
    type: string,
    payload: Record<string, unknown> = {},
    options?: { lockKey?: string; bypassLock?: boolean }
  ): boolean {
    if (!options?.bypassLock && pendingAction.value !== null) {
      return false
    }
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      showError('连接已断开，正在尝试重连...')
      return false
    }
    if (!options?.bypassLock) {
      setPendingAction(options?.lockKey ?? type)
    }
    try {
      ws.send(JSON.stringify({ type, payload }))
      return true
    } catch {
      clearPendingAction()
      showError('指令发送失败，请重试')
      return false
    }
  }

  function sitDealer() {
    send('sit_dealer')
  }
  function sitPlayer(seatNo: number) {
    send('sit_player', { seat_no: seatNo })
  }
  function leaveSeat() {
    send('leave_seat')
  }
  function toggleReady() {
    send('toggle_ready')
  }
  function startRound() {
    send('start_round')
  }
  function placeAnte(amount: number) {
    if (send('place_ante', { amount })) {
      soundEngine.playChip()
    }
  }
  function playerAction(action: 'call' | 'fold') {
    if (send('player_action', { action }, { lockKey: `player_action:${action}` })) {
      if (action === 'call') soundEngine.playChip()
    }
  }
  function summonBotDealer() {
    send('summon_bot_dealer')
  }
  function dismissBotDealer() {
    send('dismiss_bot_dealer')
  }
  function addBotPlayer(seatNo: number) {
    send('add_bot_player', { seat_no: seatNo })
  }
  function removeBotPlayer(seatNo: number) {
    send('remove_bot_player', { seat_no: seatNo })
  }
  function sendReaction(reactionId: string) {
    if (reactionCooldown.value) return
    if (send('send_reaction', { reaction_id: reactionId }, { bypassLock: true })) {
      reactionCooldown.value = true
      if (reactionCooldownTimer) window.clearTimeout(reactionCooldownTimer)
      reactionCooldownTimer = window.setTimeout(() => {
        reactionCooldown.value = false
        reactionCooldownTimer = null
      }, 2000)
    }
  }
  function dismissAllBotPlayers() {
    if (pendingAction.value !== null) return
    const seats = botPlayerSeatNos.value
    if (seats.length === 0) return
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      showError('连接已断开，正在尝试重连...')
      return
    }
    setPendingAction('dismiss_all_bots')
    for (const seatNo of seats) {
      send('remove_bot_player', { seat_no: seatNo }, { bypassLock: true })
    }
  }

  return {
    state,
    displayState,
    showdown,
    showdownPace,
    dealerFirstPerson,
    isShowdownAnimating,
    connected,
    errorToast,
    remainingSeconds,
    muted,
    volume,
    autoSort,
    roundResult,
    roomAccessRequired,
    roomAccessError,
    otherRoomSeatConflict,
    transferringSeat,
    pendingAction,
    seatReactions,
    reactionCooldown,
    eventLogs,
    sessionRounds,
    lastSettlementSnapshot,
    lastSettlementRoundSeq,
    seatNicknames,
    dealerNicknameSnapshot,
    myPlayerSeat,
    totalTablePot,
    totalAntePot,
    occupiedPlayerCount,
    botPlayerSeatNos,
    sessionNetProfit,
    sessionWins,
    sessionWinRate,
    connect,
    disconnect,
    toggleMute,
    setVolume,
    toggleAutoSort,
    toggleShowdownPace,
    toggleDealerFirstPerson,
    skipShowdown,
    dismissResult,
    dismissOtherRoomSeatConflict,
    confirmTransferSeat,
    clearEventLogs,
    sitDealer,
    sitPlayer,
    leaveSeat,
    toggleReady,
    startRound,
    placeAnte,
    playerAction,
    summonBotDealer,
    dismissBotDealer,
    addBotPlayer,
    removeBotPlayer,
    sendReaction,
    dismissAllBotPlayers,
  }
})
