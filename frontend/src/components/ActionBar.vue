<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { DealerSeat, PlayerSeat, RulesConfig, TableReactionOption } from '../types/game'
import type { DealerRiskMetrics } from '../utils/dealerRisk'
import { analyzeHand } from '../utils/handSort'
import PlayingCard from './PlayingCard.vue'

export interface DealerConsoleSummary {
  readyCount: number
  seatedCount: number
  inRoundCount: number
  betCount: number
  callCount: number
  foldCount: number
  pendingCount: number
  totalPot: number
}

const props = withDefaults(
  defineProps<{
    phase: string
    myRole: 'dealer' | 'player' | null
    mySeat: PlayerSeat | null
    myHandHint: string | null
    rules: RulesConfig
    firstEmptySeatNo: number | null
    bumpableBotSeatNo?: number | null
    autoSort?: boolean
    pendingAction?: string | null
    showReliefButton?: boolean
    reliefAmount?: number
    reliefRemaining?: number
    claimingRelief?: boolean
    reactions?: TableReactionOption[]
    reactionCooldown?: boolean
    showReactions?: boolean
    dealer?: DealerSeat | null
    canDealerStart?: boolean
    dealerSummary?: DealerConsoleSummary | null
    dealerRisk?: DealerRiskMetrics | null
    showDealerRisk?: boolean
    isShowdownAnimating?: boolean
    showdownDealerText?: string | null
  }>(),
  {
    bumpableBotSeatNo: null,
    autoSort: true,
    pendingAction: null,
    showReliefButton: false,
    reliefAmount: 2000,
    reliefRemaining: 0,
    claimingRelief: false,
    reactions: () => [],
    reactionCooldown: false,
    showReactions: false,
    dealer: null,
    canDealerStart: false,
    dealerSummary: null,
    dealerRisk: null,
    showDealerRisk: false,
    isShowdownAnimating: false,
    showdownDealerText: null,
  }
)

const isActionPending = computed(() => props.pendingAction !== null)

const emit = defineEmits<{
  placeAnte: [amount: number]
  playerAction: [action: 'call' | 'fold']
  leaveSeat: []
  toggleReady: []
  sitPlayer: [seatNo: number]
  toggleAutoSort: []
  claimRelief: []
  sendReaction: [reactionId: string]
  toggleReactions: []
  toggleDealerRisk: []
  startRound: []
  skipShowdown: []
}>()

const selectedAnte = ref(props.rules.min_ante)

watch(
  () => props.rules.min_ante,
  (val) => {
    if (selectedAnte.value < val || selectedAnte.value > props.rules.max_ante) {
      selectedAnte.value = val
    }
  },
  { immediate: true }
)

const canBet = computed(
  () =>
    props.myRole === 'player' &&
    props.phase === 'BETTING' &&
    props.mySeat?.in_round &&
    props.mySeat.ante === 0
)

const canAct = computed(
  () =>
    props.myRole === 'player' &&
    props.phase === 'ACTION' &&
    props.mySeat?.in_round &&
    props.mySeat.ante > 0 &&
    props.mySeat.action === null
)

const maxAffordableAnte = computed(() => {
  if (!props.mySeat) return 0
  return Math.min(
    props.rules.max_ante,
    Math.floor(props.mySeat.chips / props.rules.min_balance_multiplier_for_ante)
  )
})

const anteInvalid = computed(
  () =>
    selectedAnte.value > maxAffordableAnte.value ||
    selectedAnte.value < props.rules.min_ante ||
    !Number.isInteger(selectedAnte.value)
)

function submitAnte() {
  if (!canBet.value || isActionPending.value) return
  const normalized = Math.floor(Number(selectedAnte.value) || 0)
  selectedAnte.value = normalized
  if (normalized < props.rules.min_ante || normalized > maxAffordableAnte.value) return
  emit('placeAnte', normalized)
}

const isImmediateLeave = computed(
  () =>
    props.phase === 'WAITING' ||
    !props.mySeat?.in_round ||
    (props.phase === 'BETTING' && props.mySeat.ante === 0)
)

const isFolded = computed(() => props.mySeat?.action === 'fold' || props.mySeat?.action === 'timeout_fold')

// Auto-sort & hand analysis
const analyzedHand = computed(() => analyzeHand(props.mySeat?.cards ?? []))

const displayCards = computed(() => {
  const cards = props.mySeat?.cards ?? []
  const slots = cards.map((code, idx) => ({ slotId: idx, code }))
  if (props.autoSort && analyzedHand.value.category !== null) {
    const byCode = new Map(slots.map((item) => [item.code, item]))
    const ordered: { slotId: number; code: string | null }[] = []
    for (const c of analyzedHand.value.sortedCards) {
      const found = byCode.get(c)
      if (found) ordered.push(found)
    }
    if (ordered.length === slots.length) {
      return ordered
    }
  }
  return slots
})

const effectiveHandHint = computed(() => analyzedHand.value.labelZh || props.myHandHint)

// Anti-misclick fold guard for One Pair+ and A-K high hands
const foldConfirmActive = ref(false)
const foldConfirmSeconds = ref(0)
const foldConfirmShakeKey = ref(0)
let foldConfirmTimer: number | null = null

const needsFoldGuard = computed(() => analyzedHand.value.foldGuard !== 'none')
const foldGuardLabel = computed(() => effectiveHandHint.value || '强牌')

function cancelFoldConfirm() {
  if (foldConfirmTimer !== null) {
    window.clearInterval(foldConfirmTimer)
    foldConfirmTimer = null
  }
  foldConfirmActive.value = false
  foldConfirmSeconds.value = 0
}

function handleCallClick() {
  if (!canAct.value || isActionPending.value) return
  cancelFoldConfirm()
  emit('playerAction', 'call')
}

function handleFoldClick() {
  if (!canAct.value || isActionPending.value) return
  if (!needsFoldGuard.value || foldConfirmActive.value) {
    cancelFoldConfirm()
    emit('playerAction', 'fold')
    return
  }
  cancelFoldConfirm()
  foldConfirmActive.value = true
  foldConfirmSeconds.value = 3
  foldConfirmShakeKey.value += 1
  foldConfirmTimer = window.setInterval(() => {
    foldConfirmSeconds.value -= 1
    if (foldConfirmSeconds.value <= 0) {
      cancelFoldConfirm()
    }
  }, 1000)
}

watch(
  [() => props.phase, () => props.mySeat?.action ?? null, () => props.mySeat?.cards.join(',') ?? ''],
  () => {
    cancelFoldConfirm()
  }
)

onBeforeUnmount(() => {
  cancelFoldConfirm()
})

function chipLabel(n: number) {
  if (n >= 1_000_000) return `${n / 1_000_000}M`
  if (n >= 1000) return `${n / 1000}K`
  return String(n)
}

function selectQuickChipByIndex(index: number) {
  if (!canBet.value) return
  const chip = props.rules.quick_chips[index]
  if (chip !== undefined && chip <= maxAffordableAnte.value) {
    selectedAnte.value = chip
  }
}

defineExpose({
  canBet,
  canAct,
  selectQuickChipByIndex,
  submitAnte,
  triggerCall: handleCallClick,
  triggerFold: handleFoldClick,
})
</script>

<template>
  <div class="relative z-10 border-t border-amber-400/20 bg-gradient-to-t from-slate-950 via-slate-950/95 to-slate-900/90 backdrop-blur-xl px-3 sm:px-4 py-2.5 sm:py-3 shadow-[0_-12px_40px_rgba(0,0,0,0.55)]">
    <!-- Top glow line -->
    <div class="absolute inset-x-0 -top-px h-px bg-gradient-to-r from-transparent via-amber-300/70 to-transparent" />

    <div class="max-w-[1680px] mx-auto flex flex-col lg:flex-row items-center justify-between gap-2.5 sm:gap-3.5">
      <!-- My enlarged hand OR Dealer Live Console -->
      <div
        class="flex flex-col sm:flex-row items-center gap-2 sm:gap-4"
        :class="myRole === 'dealer' ? 'min-h-[54px] sm:min-h-[60px]' : 'min-h-[92px] sm:min-h-[112px]'"
      >
        <template v-if="myRole === 'dealer' && dealer">
          <div class="flex flex-wrap items-center justify-center sm:justify-start gap-2 sm:gap-3">
            <div class="flex items-center gap-2 px-3 py-1.5 rounded-2xl bg-gradient-to-r from-amber-500/20 via-amber-400/10 to-transparent border border-amber-400/40">
              <span class="text-lg leading-none">👑</span>
              <div class="leading-tight">
                <div class="text-xs font-black text-amber-200 tracking-wide">庄家主控台</div>
                <div class="text-[11px] text-slate-300 font-mono">
                  <template v-if="phase === 'WAITING' && dealerSummary">
                    已准备 <b class="text-emerald-300">{{ dealerSummary.readyCount }}</b>/{{ dealerSummary.seatedCount }} 席
                    <span
                      v-if="dealer.chips < rules.dealer_min_chips"
                      class="ml-1.5 text-rose-300 font-sans font-semibold"
                    >
                      · 余额不足上庄门槛 {{ rules.dealer_min_chips.toLocaleString() }}
                    </span>
                    <span
                      v-else-if="canDealerStart"
                      class="ml-1.5 text-emerald-300 font-sans font-semibold"
                    >
                      · 随时可发牌
                    </span>
                    <span v-else class="ml-1.5 text-slate-400 font-sans">· 等待闲家准备</span>
                  </template>
                  <template v-else-if="phase === 'BETTING' && dealerSummary">
                    下注进度 <b class="text-amber-200">{{ dealerSummary.betCount }}</b>/{{ dealerSummary.inRoundCount }} 席 · 底池 🪙 <b class="text-amber-300">{{ dealerSummary.totalPot.toLocaleString() }}</b>
                  </template>
                  <template v-else-if="phase === 'ACTION' && dealerSummary">
                    跟注 <b class="text-emerald-300">{{ dealerSummary.callCount }}</b> · 弃牌 <b class="text-rose-300">{{ dealerSummary.foldCount }}</b> · 待决策 <b class="text-sky-300">{{ dealerSummary.pendingCount }}</b> · 底池 🪙 <b class="text-amber-300">{{ dealerSummary.totalPot.toLocaleString() }}</b>
                  </template>
                  <template v-else-if="phase === 'SHOWDOWN'">
                    <span class="font-sans font-semibold text-amber-100">{{ showdownDealerText || '正在逐张揭晓底牌并结算…' }}</span>
                  </template>
                  <template v-else>
                    你正在坐庄 · 随时掌控发牌与赔付
                  </template>
                </div>
              </div>
            </div>

            <!-- Live Human Dealer Risk Exposure Pill + Detail Popover -->
            <div v-if="dealerRisk && dealerRisk.level !== 'empty'" class="sm:relative" @click.stop>
              <button
                type="button"
                class="flex flex-wrap items-center gap-1.5 sm:gap-2 px-2.5 sm:px-3 py-1.5 rounded-2xl border text-left transition-all"
                :class="[
                  showDealerRisk ? 'ring-1 ring-amber-300/70' : '',
                  dealerRisk.level === 'danger' || dealerRisk.level === 'below_min'
                    ? 'bg-rose-950/55 hover:bg-rose-950/75 border-rose-500/55 text-rose-100'
                    : dealerRisk.level === 'warn'
                      ? 'bg-amber-950/55 hover:bg-amber-950/75 border-amber-400/55 text-amber-100'
                      : dealerRisk.level === 'locked_win'
                        ? 'bg-emerald-950/60 hover:bg-emerald-950/80 border-emerald-400/60 text-emerald-100'
                        : 'bg-black/45 hover:bg-black/60 border-white/15 hover:border-amber-400/45 text-slate-100',
                ]"
                title="点击查看真人坐庄实时风险敞口与逐席明细"
                @click="$emit('toggleDealerRisk')"
              >
                <span
                  class="px-1.5 py-0.5 rounded-md border text-[10px] font-black shrink-0"
                  :class="dealerRisk.badgeClass"
                >
                  {{ dealerRisk.badgeLabel }}
                </span>

                <template v-if="dealerRisk.level === 'locked_win'">
                  <span class="text-[11px] font-mono font-bold text-emerald-300">
                    已锁收益 +{{ dealerRisk.lockedFoldGain.toLocaleString() }}
                  </span>
                </template>
                <template v-else-if="phase === 'BETTING' || phase === 'ACTION'">
                  <span class="text-[11px] font-mono text-slate-300">
                    常规
                    <b :class="dealerRisk.regularNetLoss > 0 ? 'text-amber-300' : 'text-emerald-300'">
                      {{ dealerRisk.regularNetLoss > 0 ? `-${dealerRisk.regularNetLoss.toLocaleString()}` : '0' }}
                    </b>
                  </span>
                  <span class="text-slate-600">·</span>
                  <span class="text-[11px] font-mono text-slate-300">
                    {{ dealerRisk.cappedByHandLimit ? '封顶' : dealerRisk.canBustOnExtreme ? '爆仓限' : '最高' }}
                    <b :class="dealerRisk.actualMaxNetLoss > 0 ? 'text-rose-300' : 'text-emerald-300'">
                      {{ dealerRisk.actualMaxNetLoss > 0 ? `-${dealerRisk.actualMaxNetLoss.toLocaleString()}` : '0' }}
                    </b>
                  </span>
                  <span
                    v-if="dealerRisk.lockedFoldGain > 0"
                    class="hidden sm:inline-flex px-1.5 py-px rounded bg-emerald-500/20 border border-emerald-400/40 text-[10px] font-mono font-bold text-emerald-300"
                  >
                    弃牌 +{{ dealerRisk.lockedFoldGain.toLocaleString() }}
                  </span>
                </template>
                <template v-else>
                  <span class="text-[11px] font-mono text-slate-300">
                    下庄余量
                    <b :class="dealerRisk.thresholdCushion >= 0 ? 'text-emerald-300' : 'text-rose-300'">
                      {{ dealerRisk.thresholdCushion >= 0 ? '+' : '' }}{{ dealerRisk.thresholdCushion.toLocaleString() }}
                    </b>
                  </span>
                  <template v-if="phase === 'WAITING' && dealerRisk.projectedSeatCount > 0">
                    <span class="hidden sm:inline text-slate-600">·</span>
                    <span class="hidden sm:inline text-[11px] font-mono text-slate-400">
                      预估常规
                      <b class="text-amber-200">-{{ dealerRisk.regularNetLoss.toLocaleString() }}</b>
                    </span>
                  </template>
                </template>

                <span class="text-[10px] text-slate-400 ml-0.5">{{ showDealerRisk ? '▲' : '▼' }}</span>
              </button>

              <!-- Interactive Dealer Risk Breakdown Popover -->
              <Transition name="fade">
                <div
                  v-if="showDealerRisk"
                  class="absolute inset-x-3 sm:inset-x-auto sm:left-0 bottom-full mb-2 sm:w-[368px] rounded-2xl bg-[#091319] border border-amber-400/45 p-3.5 shadow-2xl shadow-black/90 z-50 space-y-3"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div>
                      <div class="text-xs font-black text-amber-200 flex items-center gap-1.5">
                        <span>🛡️ 真人坐庄实时风险敞口</span>
                      </div>
                      <div class="text-[10px] text-slate-400 mt-0.5">
                        {{
                          dealerRisk.isProjectedWaiting
                            ? `等待开局 · 按 ${dealerRisk.projectedSeatCount} 席满底注预估`
                            : phase === 'BETTING' || phase === 'ACTION'
                              ? `本局实测 · ${dealerRisk.calledSeatCount} 跟注 / ${dealerRisk.pendingSeatCount} 待决 / ${dealerRisk.foldedSeatCount} 弃牌`
                              : '本局已进入摊牌结算'
                        }}
                      </div>
                    </div>
                    <span
                      class="px-2 py-0.5 rounded-full border text-[10px] font-bold shrink-0"
                      :class="dealerRisk.badgeClass"
                    >
                      {{ dealerRisk.badgeLabel }}
                    </span>
                  </div>

                  <!-- Risk Pressure Meter -->
                  <div class="space-y-1">
                    <div class="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                      <div
                        class="h-full rounded-full transition-all duration-500"
                        :class="dealerRisk.barClass"
                        :style="{ width: `${dealerRisk.pressureRatio}%` }"
                      />
                    </div>
                    <p class="text-[11px] text-slate-300 leading-snug">{{ dealerRisk.summaryHint }}</p>
                  </div>

                  <!-- 4-Card Exposure Breakdown -->
                  <div class="grid grid-cols-2 gap-2 text-[11px]">
                    <div class="rounded-xl bg-black/45 border border-white/10 p-2">
                      <div class="text-[10px] text-slate-400">常规全赔 (1:1 高牌/一对)</div>
                      <div
                        class="font-mono font-black text-sm mt-0.5"
                        :class="dealerRisk.regularNetLoss > 0 ? 'text-amber-300' : 'text-emerald-300'"
                      >
                        {{ dealerRisk.regularNetLoss > 0 ? `-${dealerRisk.regularNetLoss.toLocaleString()}` : '0' }}
                      </div>
                    </div>
                    <div class="rounded-xl bg-black/45 border border-white/10 p-2">
                      <div class="text-[10px] text-slate-400">中大牌参考 (同花 5:1)</div>
                      <div
                        class="font-mono font-black text-sm mt-0.5"
                        :class="dealerRisk.midHandNetLoss > 0 ? 'text-orange-300' : 'text-emerald-300'"
                      >
                        {{ dealerRisk.midHandNetLoss > 0 ? `-${dealerRisk.midHandNetLoss.toLocaleString()}` : '0' }}
                      </div>
                    </div>
                    <div class="rounded-xl bg-black/45 border border-white/10 p-2">
                      <div class="text-[10px] text-slate-400">
                        {{
                          dealerRisk.cappedByHandLimit
                            ? `极端封顶 (${dealerRisk.handCapPerSeat?.toLocaleString()}/手)`
                            : dealerRisk.canBustOnExtreme
                              ? `极端赔付 (爆仓保护)`
                              : `极端理论 (${dealerRisk.maxPaytableMultiplier}:1)`
                        }}
                      </div>
                      <div
                        class="font-mono font-black text-sm mt-0.5"
                        :class="dealerRisk.actualMaxNetLoss > 0 ? 'text-rose-300' : 'text-emerald-300'"
                      >
                        {{ dealerRisk.actualMaxNetLoss > 0 ? `-${dealerRisk.actualMaxNetLoss.toLocaleString()}` : '0' }}
                      </div>
                    </div>
                    <div class="rounded-xl bg-black/45 border border-white/10 p-2">
                      <div class="text-[10px] text-slate-400">下庄余量 (门槛 {{ dealerRisk.dealerMinChips.toLocaleString() }})</div>
                      <div
                        class="font-mono font-black text-sm mt-0.5"
                        :class="dealerRisk.thresholdCushion >= 0 ? 'text-emerald-300' : 'text-rose-300'"
                      >
                        {{ dealerRisk.thresholdCushion >= 0 ? '+' : '' }}{{ dealerRisk.thresholdCushion.toLocaleString() }}
                      </div>
                    </div>
                  </div>

                  <!-- Locked Fold Income + Effective Pool Strip -->
                  <div class="flex items-center justify-between px-2.5 py-1.5 rounded-xl bg-black/35 border border-white/5 text-[11px]">
                    <span class="text-slate-400">
                      已锁弃牌收益
                      <b class="font-mono text-emerald-300 ml-1">+{{ dealerRisk.lockedFoldGain.toLocaleString() }}</b>
                    </span>
                    <span class="text-slate-400">
                      可用赔付池
                      <b class="font-mono text-amber-200 ml-1">{{ dealerRisk.effectivePool.toLocaleString() }}</b>
                    </span>
                  </div>

                  <!-- Per-Seat Live Exposure List -->
                  <div v-if="dealerRisk.seats.length > 0" class="space-y-1">
                    <div class="text-[10px] font-semibold text-slate-400">
                      {{ dealerRisk.isProjectedWaiting ? '逐席满底注预估敞口' : '逐席实时敞口明细' }}
                    </div>
                    <div class="space-y-1 max-h-32 overflow-y-auto thin-scrollbar pr-0.5">
                      <div
                        v-for="seat in dealerRisk.seats"
                        :key="seat.seatNo"
                        class="flex items-center justify-between gap-2 px-2 py-1 rounded-lg bg-black/30 border border-white/5 text-[11px]"
                      >
                        <div class="flex items-center gap-1.5 min-w-0">
                          <span class="font-mono text-[10px] text-slate-500">#{{ seat.seatNo }}</span>
                          <span class="font-semibold text-slate-100 truncate">{{ seat.nickname }}</span>
                          <span
                            class="px-1 py-px rounded text-[9px] font-bold shrink-0"
                            :class="
                              seat.status === 'folded'
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : seat.status === 'called'
                                  ? 'bg-sky-500/20 text-sky-200'
                                  : seat.status === 'unbet'
                                    ? 'bg-slate-700/70 text-slate-400'
                                    : 'bg-amber-500/20 text-amber-200'
                            "
                          >
                            {{
                              seat.status === 'folded'
                                ? '已弃牌'
                                : seat.status === 'called'
                                  ? '已跟注'
                                  : seat.status === 'unbet'
                                    ? '未下注'
                                    : dealerRisk.isProjectedWaiting
                                      ? '满注预估'
                                      : '待决策'
                            }}
                          </span>
                        </div>
                        <div class="font-mono text-[10px] shrink-0 text-right">
                          <span v-if="seat.status === 'folded'" class="text-emerald-300 font-bold">
                            +{{ seat.ante.toLocaleString() }}
                          </span>
                          <span v-else-if="seat.status === 'unbet'" class="text-slate-500">待下注</span>
                          <span v-else class="text-slate-300">
                            1:1 <b class="text-amber-300">-{{ seat.regularPayout.toLocaleString() }}</b>
                            <span class="text-slate-600 mx-0.5">/</span>
                            <b class="text-rose-300">-{{ seat.maxPayout.toLocaleString() }}</b>
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </Transition>
            </div>

            <button
              type="button"
              class="px-2.5 py-1.5 rounded-xl text-[11px] font-semibold border transition-colors flex items-center gap-1"
              :class="
                autoSort
                  ? 'bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border-emerald-400/40'
                  : 'bg-slate-800/80 hover:bg-slate-700/80 text-slate-300 border-slate-600/60'
              "
              :title="autoSort ? '摊牌时按牌型自动理牌（点击切回原序）' : '摊牌保持发牌原序（点击开启自动理牌）'"
              @click="$emit('toggleAutoSort')"
            >
              <span>⇅</span>
              <span>{{ autoSort ? '自动理牌' : '发牌原序' }}</span>
            </button>
          </div>
        </template>
        <template v-else-if="mySeat && mySeat.cards.length > 0">
          <!-- Mobile compact hand hint + sort toggle bar (< sm) -->
          <div class="flex sm:hidden items-center justify-center gap-2">
            <span
              v-if="effectiveHandHint"
              class="px-2.5 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/50 text-xs font-black text-amber-200"
            >
              {{ effectiveHandHint }}
            </span>
            <button
              type="button"
              class="px-2 py-0.5 rounded-full text-[10px] font-semibold border transition-colors"
              :class="
                autoSort
                  ? 'bg-emerald-500/15 text-emerald-200 border-emerald-400/40'
                  : 'bg-slate-800/80 text-slate-300 border-slate-600/60'
              "
              :title="autoSort ? '当前按牌型自动理牌，点击切换发牌原序' : '当前为发牌原序，点击开启自动理牌'"
              @click="$emit('toggleAutoSort')"
            >
              {{ autoSort ? '⇅ 自动理牌' : '⇅ 原序' }}
            </button>
          </div>

          <TransitionGroup
            tag="div"
            name="card-reorder"
            class="flex items-center gap-1 sm:gap-1.5"
          >
            <PlayingCard
              v-for="item in displayCards"
              :key="item.slotId"
              :code="item.code"
              size="lg"
              :deal-index="item.slotId"
              :dimmed="isFolded"
              :emphasized="Boolean(!isFolded && item.code && analyzedHand.keyCards.has(item.code))"
            />
          </TransitionGroup>

          <!-- Desktop / Tablet hand hint + sort toggle (>= sm) -->
          <div class="hidden sm:flex flex-col gap-1.5 items-start">
            <Transition name="swap" mode="out-in">
              <div v-if="effectiveHandHint" :key="effectiveHandHint" class="flex flex-col gap-1">
                <span class="text-[11px] tracking-widest text-slate-400">当前牌型</span>
                <span
                  class="px-3.5 py-1 rounded-xl bg-gradient-to-r from-amber-500/25 via-amber-300/15 to-amber-500/25 border border-amber-400/60 font-black text-base shadow-lg shadow-amber-500/10 whitespace-nowrap"
                >
                  <span class="text-gold-gradient">{{ effectiveHandHint }}</span>
                </span>
              </div>
            </Transition>
            <button
              type="button"
              class="px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-colors flex items-center gap-1"
              :class="
                autoSort
                  ? 'bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border-emerald-400/40'
                  : 'bg-slate-800/80 hover:bg-slate-700/80 text-slate-300 border-slate-600/60'
              "
              :title="autoSort ? '按牌型自动理牌（点击切回发牌原序）' : '发牌原序（点击开启自动理牌）'"
              @click="$emit('toggleAutoSort')"
            >
              <span>⇅</span>
              <span>{{ autoSort ? '自动理牌' : '发牌原序' }}</span>
            </button>
          </div>
        </template>
        <div v-else class="flex items-center gap-3 text-xs sm:text-sm text-slate-300 max-w-md">
          <span class="text-2xl sm:text-3xl opacity-80">{{ myRole === 'dealer' ? '👑' : myRole === 'player' ? '🎴' : '👀' }}</span>
          <span>
            <template v-if="myRole === 'dealer'">你当前是庄家，负责坐庄赔付并控制发牌。</template>
            <template v-else-if="myRole === 'player'">你已入座 <b class="text-amber-300">{{ mySeat?.seat_no }}</b> 号闲家位。</template>
            <template v-else-if="phase === 'WAITING'">你正在观战，可点击上方抢庄或入座闲家位，也可召唤 AI 荷官/AI 牌手单人开局。</template>
            <template v-else-if="firstEmptySeatNo !== null">本局进行中，你正在观战，可入座 #{{ firstEmptySeatNo }} 空位并于下局参战。</template>
            <template v-else>本局进行中且闲家席已满，你正在观战。</template>
          </span>
        </div>
      </div>

      <!-- Interactive Controls -->
      <div class="flex flex-wrap items-center justify-center gap-2.5 sm:gap-3">
        <Transition name="swap" mode="out-in">
          <!-- Betting phase controls -->
          <div v-if="canBet" key="bet" class="flex flex-wrap items-center justify-center gap-2.5 sm:gap-3">
            <div class="flex flex-wrap items-center justify-center gap-2 sm:gap-2.5 bg-black/30 px-2.5 sm:px-3 py-1.5 sm:py-2 rounded-2xl border border-white/10">
              <button
                v-for="(chip, ci) in rules.quick_chips"
                :key="chip"
                :disabled="chip > maxAffordableAnte"
                class="casino-chip w-10 h-10 sm:w-11 sm:h-11 text-[10px] sm:text-[11px] transition-all duration-200 disabled:opacity-30 disabled:grayscale disabled:cursor-not-allowed"
                :class="[
                  `chip-c${ci % 6}`,
                  selectedAnte === chip ? '-translate-y-2 scale-110 outline outline-2 outline-offset-2 outline-amber-300' : 'hover:-translate-y-1 hover:scale-105',
                ]"
                :title="`底注 ${chip}`"
                @click="selectedAnte = chip"
              >
                <span class="relative z-10">{{ chipLabel(chip) }}</span>
              </button>
              <input
                v-model.number="selectedAnte"
                type="number"
                :min="rules.min_ante"
                :max="maxAffordableAnte"
                step="1"
                aria-label="自定义底注金额"
                class="input-field w-20 px-2 py-1.5 text-xs font-mono text-amber-200"
              />
            </div>
            <button
              :disabled="anteInvalid || isActionPending"
              class="btn px-5 sm:px-6 py-2.5 sm:py-3 rounded-2xl font-black text-xs sm:text-sm disabled:bg-slate-700 disabled:text-slate-400 disabled:shadow-none disabled:cursor-not-allowed"
              :class="anteInvalid || isActionPending ? '' : 'btn-gold animate-glow-pulse'"
              @click="submitAnte"
            >
              <template v-if="pendingAction === 'place_ante'">
                <span class="inline-flex items-center gap-1.5">
                  <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                  <span>下注提交中…</span>
                </span>
              </template>
              <template v-else>
                <span class="block">
                  下底注 {{ selectedAnte }}
                  <kbd class="hidden xl:inline-block ml-1 px-1 py-px text-[9px] rounded bg-black/25 font-mono">↵</kbd>
                </span>
                <span class="block text-[10px] font-semibold opacity-75">需余额 ≥ {{ selectedAnte * rules.min_balance_multiplier_for_ante }}</span>
              </template>
            </button>
          </div>

          <!-- Action phase controls -->
          <div v-else-if="canAct && mySeat" key="act" class="flex flex-wrap items-center justify-center gap-2 sm:gap-3">
            <button
              :disabled="isActionPending"
              class="btn btn-emerald px-5 sm:px-7 py-2.5 sm:py-3 rounded-2xl font-black text-xs sm:text-sm disabled:opacity-55 disabled:cursor-not-allowed disabled:animate-none"
              :class="isActionPending ? '' : 'animate-glow-pulse'"
              @click="handleCallClick"
            >
              <template v-if="pendingAction === 'player_action:call'">
                <span class="inline-flex items-center gap-1.5">
                  <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                  <span>提交加注中…</span>
                </span>
              </template>
              <template v-else>
                <span class="block">
                  💰 跟注加注
                  <kbd class="hidden xl:inline-block ml-1 px-1 py-px text-[9px] rounded bg-black/25 font-mono">C</kbd>
                </span>
                <span class="block text-[10px] sm:text-[11px] font-bold opacity-80">+{{ (mySeat.ante * rules.call_bet_multiplier).toLocaleString() }}</span>
              </template>
            </button>

            <div class="flex items-center gap-1.5">
              <button
                :key="foldConfirmActive ? `confirm-${foldConfirmShakeKey}` : 'fold-normal'"
                :disabled="isActionPending"
                class="btn px-4 sm:px-6 py-2.5 sm:py-3 rounded-2xl font-black text-xs sm:text-sm transition-colors disabled:opacity-55 disabled:cursor-not-allowed"
                :class="
                  foldConfirmActive
                    ? 'bg-gradient-to-b from-amber-400 via-rose-600 to-rose-800 text-white ring-2 ring-amber-300 shadow-[0_0_24px_rgba(251,191,36,0.5)] animate-shake'
                    : 'btn-rose'
                "
                @click="handleFoldClick"
              >
                <template v-if="pendingAction === 'player_action:fold'">
                  <span class="inline-flex items-center gap-1.5">
                    <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                    <span>提交弃牌中…</span>
                  </span>
                </template>
                <template v-else-if="foldConfirmActive">
                  <span class="block whitespace-nowrap">⚠️ 确定弃【{{ foldGuardLabel }}】?</span>
                  <span class="block text-[10px] sm:text-[11px] font-bold text-amber-100">
                    再次点击确认 ({{ foldConfirmSeconds }}s)
                  </span>
                </template>
                <template v-else>
                  <span class="block">
                    ✋ 弃牌
                    <kbd class="hidden xl:inline-block ml-1 px-1 py-px text-[9px] rounded bg-black/25 font-mono">F</kbd>
                  </span>
                  <span class="block text-[10px] sm:text-[11px] font-bold opacity-80">输底注 {{ mySeat.ante.toLocaleString() }}</span>
                </template>
              </button>

              <button
                v-if="foldConfirmActive"
                type="button"
                class="btn btn-ghost w-9 h-9 sm:w-10 sm:h-10 rounded-xl text-xs font-bold flex items-center justify-center shrink-0"
                title="取消弃牌确认"
                aria-label="取消弃牌确认"
                @click="cancelFoldConfirm"
              >
                ✕
              </button>
            </div>
          </div>
        </Transition>

        <!-- Bankruptcy / Daily Relief quick button when low on chips -->
        <button
          v-if="showReliefButton"
          type="button"
          :disabled="claimingRelief"
          class="btn btn-gold px-4 py-2 rounded-xl text-xs font-extrabold animate-glow-pulse disabled:opacity-60 disabled:cursor-not-allowed"
          @click="$emit('claimRelief')"
        >
          {{
            claimingRelief
              ? '领取救济金中…'
              : `🆘 领救济金 +${reliefAmount.toLocaleString()} (余 ${reliefRemaining} 次)`
          }}
        </button>

        <!-- Mid-round spectator quick-sit when empty seats are hidden (or bumpable AI seat) -->
        <button
          v-if="myRole === null && phase !== 'WAITING' && (firstEmptySeatNo !== null || bumpableBotSeatNo !== null)"
          :disabled="isActionPending"
          class="btn px-4 py-2 rounded-xl text-xs font-bold disabled:opacity-55 disabled:cursor-not-allowed"
          :class="firstEmptySeatNo !== null ? 'btn-emerald' : 'btn-gold'"
          @click="$emit('sitPlayer', (firstEmptySeatNo ?? bumpableBotSeatNo)!)"
        >
          {{
            pendingAction === 'sit_player'
              ? '入座提交中…'
              : firstEmptySeatNo !== null
                ? `入座 #${firstEmptySeatNo} 空位（下局参战）`
                : `👑 顶替 AI 入座 #${bumpableBotSeatNo}（下局参战）`
          }}
        </button>

        <!-- Quick Reactions Popover Trigger -->
        <div v-if="reactions.length > 0" class="relative" @click.stop>
          <button
            type="button"
            class="btn btn-ghost px-3 py-2 rounded-xl text-xs font-semibold flex items-center gap-1"
            :class="showReactions ? 'border-amber-400/60 text-amber-200' : ''"
            title="发送快捷表情与短语 (快捷键 E)"
            @click="$emit('toggleReactions')"
          >
            <span>😊</span>
            <span class="hidden sm:inline">互动</span>
          </button>
          <Transition name="fade">
            <div
              v-if="showReactions"
              class="absolute bottom-full right-0 mb-2 w-72 sm:w-80 rounded-2xl glass-panel border border-amber-400/40 p-3 shadow-2xl shadow-black/80 z-50 space-y-2"
            >
              <div class="flex items-center justify-between text-[11px]">
                <span class="font-bold text-amber-200">快捷表情 &amp; 短语</span>
                <span class="text-slate-400">{{ reactionCooldown ? '冷却中 (2s)...' : '点击即发送' }}</span>
              </div>
              <div class="grid grid-cols-2 gap-1.5">
                <button
                  v-for="item in reactions"
                  :key="item.id"
                  type="button"
                  :disabled="reactionCooldown"
                  class="flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-black/40 hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-left text-xs text-slate-100 transition-colors disabled:opacity-45 disabled:cursor-not-allowed"
                  @click="$emit('sendReaction', item.id)"
                >
                  <span class="text-base leading-none shrink-0">{{ item.emoji }}</span>
                  <span class="truncate">{{ item.text }}</span>
                </button>
              </div>
            </div>
          </Transition>
        </div>

        <!-- Seat utility controls for dealer -->
        <template v-if="myRole === 'dealer' && dealer">
          <button
            v-if="phase === 'WAITING'"
            type="button"
            :disabled="!canDealerStart || isActionPending"
            class="btn px-5 sm:px-6 py-2.5 rounded-xl text-xs sm:text-sm font-black disabled:opacity-50 disabled:cursor-not-allowed disabled:animate-none"
            :class="canDealerStart && !isActionPending ? 'btn-emerald animate-glow-pulse' : 'bg-slate-700/80 text-slate-400'"
            @click="$emit('startRound')"
          >
            <template v-if="pendingAction === 'start_round'">
              <span class="inline-flex items-center gap-1.5">
                <span class="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" />
                <span>发牌提交中…</span>
              </span>
            </template>
            <template v-else>
              <span>▶ 立即开始发牌</span>
              <kbd class="hidden xl:inline-block ml-1.5 px-1 py-px text-[9px] rounded bg-black/25 font-mono">Space</kbd>
            </template>
          </button>
          <button
            v-if="isShowdownAnimating"
            type="button"
            class="btn btn-ghost px-3.5 py-2 rounded-xl text-xs font-bold border-amber-400/40 text-amber-200"
            @click="$emit('skipShowdown')"
          >
            ⏭ 跳过动画
          </button>
          <button
            type="button"
            :disabled="isActionPending"
            :title="
              phase !== 'WAITING' && dealer.leave_after_round
                ? '已预约本局结束后下庄，再次点击可取消预约'
                : undefined
            "
            class="btn btn-danger-ghost px-3.5 py-2 rounded-xl text-xs font-semibold disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('leaveSeat')"
          >
            {{
              pendingAction === 'leave_seat'
                ? '处理中…'
                : phase === 'WAITING'
                  ? '下庄离座'
                  : dealer.leave_after_round
                    ? '已预约下庄（点击取消）'
                    : '本局后下庄'
            }}
          </button>
        </template>

        <!-- Seat utility controls for player -->
        <template v-else-if="myRole === 'player' && mySeat">
          <button
            v-if="phase === 'WAITING'"
            :disabled="isActionPending"
            class="btn px-4 py-2 rounded-xl text-xs font-extrabold disabled:opacity-55 disabled:cursor-not-allowed disabled:animate-none"
            :class="
              mySeat.is_ready
                ? 'bg-emerald-500/20 border border-emerald-400/60 text-emerald-300'
                : 'btn-gold animate-glow-pulse'
            "
            @click="$emit('toggleReady')"
          >
            {{ pendingAction === 'toggle_ready' ? '同步状态中…' : mySeat.is_ready ? '✓ 已准备（点击取消）' : '点击准备' }}
          </button>
          <button
            :disabled="isActionPending"
            class="btn btn-ghost px-3.5 py-2 rounded-xl text-xs font-semibold disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('leaveSeat')"
          >
            {{
              pendingAction === 'leave_seat'
                ? '处理中…'
                : isImmediateLeave
                  ? '离座'
                  : mySeat.leave_after_round
                    ? '已预约离座'
                    : '本局后离座'
            }}
          </button>
        </template>
      </div>
    </div>
  </div>
</template>
