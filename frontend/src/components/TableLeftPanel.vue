<script setup lang="ts">
import { computed } from 'vue'
import type {
  PaytableRow,
  PlayerSeat,
  RoomStatePayload,
  RoundSettlementInfo,
  SessionRoundRecord,
} from '../types/game'
import { computeDealerRisk } from '../utils/dealerRisk'
import { analyzeHand, resolveHandCategory } from '../utils/handSort'
import AnimatedNumber from './AnimatedNumber.vue'

const props = defineProps<{
  state: RoomStatePayload
  myPlayerSeat: PlayerSeat | null
  totalTablePot: number
  occupiedPlayerCount: number
  sessionRounds: SessionRoundRecord[]
  sessionNetProfit: number
  sessionWins: number
  sessionWinRate: number | null
  lastSettlement: RoundSettlementInfo | null
  myUserId: number | null
}>()

defineEmits<{
  openPaytable: []
}>()

/** Analyze player's actual 5 face-up cards when available for 1-to-1 category matching. */
const analyzedMyHand = computed(() => analyzeHand(props.myPlayerSeat?.cards ?? []))

/** Determine current player's hand rank label to display & highlight in paytable. */
const activeHandRank = computed<string | null>(() => {
  if (analyzedMyHand.value.labelZh) return analyzedMyHand.value.labelZh
  if (props.state.my_hand_hint) return props.state.my_hand_hint
  if (props.state.phase === 'SHOWDOWN' && props.state.last_settlement && props.myUserId) {
    const mine = props.state.last_settlement.players.find((p) => p.user_id === props.myUserId)
    if (mine) return mine.hand_rank_zh
  }
  return null
})

/** Resolved normalized category key: prefer direct card evaluation, fallback to strict label lookup. */
const activeHandCategory = computed(() => {
  if (analyzedMyHand.value.category) return analyzedMyHand.value.category
  return resolveHandCategory(activeHandRank.value)
})

function isRowMatched(row: PaytableRow): boolean {
  const rowCategory = row.category.trim().toLowerCase()
  if (activeHandCategory.value) {
    return rowCategory === activeHandCategory.value
  }
  const hint = activeHandRank.value
  if (!hint) return false
  const normalized = hint.trim().toLowerCase()
  const strictHint = normalized === 'a-k 高牌' || normalized === 'a-k高牌' ? '高牌' : normalized
  return (
    strictHint === rowCategory ||
    strictHint === row.name_zh.trim().toLowerCase() ||
    strictHint === row.name_en.trim().toLowerCase()
  )
}

const matchedPaytableRow = computed(() =>
  props.state.rules.paytable.find((row) => isRowMatched(row)) ?? null
)

/** Estimated win profit if current player wins with matched hand rank (respecting per-hand cap). */
const projectedWinProfit = computed<number | null>(() => {
  const seat = props.myPlayerSeat
  const row = matchedPaytableRow.value
  if (!seat || !seat.in_round || seat.ante <= 0 || !row) return null
  if (seat.action === 'fold' || seat.action === 'timeout_fold') return null
  const callBet = seat.bet > 0 ? seat.bet : seat.ante * props.state.rules.call_bet_multiplier
  const rawProfit = seat.ante + callBet * row.multiplier
  const handCap = props.state.rules.max_loss_per_round
  return handCap != null ? Math.min(rawProfit, handCap) : rawProfit
})

/** Cumulative P&L curve points for SVG sparkline (last 12 rounds). */
const sparklineData = computed(() => {
  const recent = props.sessionRounds.slice(-12)
  if (recent.length === 0) return null
  const cumulative: number[] = [0]
  let running = 0
  for (const r of recent) {
    running += r.netProfit
    cumulative.push(running)
  }
  const minVal = Math.min(...cumulative, 0)
  const maxVal = Math.max(...cumulative, 0)
  const range = Math.max(maxVal - minVal, 1)
  const width = 220
  const height = 56
  const padX = 6
  const padY = 6
  const usableW = width - padX * 2
  const usableH = height - padY * 2

  const points = cumulative.map((val, idx) => {
    const x = padX + (cumulative.length === 1 ? usableW / 2 : (idx / (cumulative.length - 1)) * usableW)
    const y = padY + (1 - (val - minVal) / range) * usableH
    return { x, y, val }
  })
  const zeroY = padY + (1 - (0 - minVal) / range) * usableH
  const polyline = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
  const area = `${padX},${zeroY.toFixed(1)} ${polyline} ${points[points.length - 1].x.toFixed(1)},${zeroY.toFixed(1)}`
  const last = points[points.length - 1]
  return { points, polyline, area, zeroY, last, width, height, positive: running >= 0 }
})

/** Exact real-time dealer risk exposure metrics (shared formula with Dealer Console). */
const liveDealerExposure = computed(() =>
  computeDealerRisk(
    props.state.dealer,
    props.state.players,
    props.state.rules,
    props.state.phase
  )
)

/** Dealer risk/bankroll health indicator. */
const dealerRisk = computed(() => {
  const exposure = liveDealerExposure.value
  if (exposure.level === 'empty') {
    return {
      status: 'empty' as const,
      label: exposure.badgeLabel,
      ratio: 0,
      barClass: exposure.barClass,
      badgeClass: exposure.badgeClass,
      hint: exposure.summaryHint,
    }
  }
  const capped = props.state.phase === 'SHOWDOWN' && props.state.last_settlement?.dealer_capped
  if (capped) {
    const settled = props.state.last_settlement
    const isBoth = Boolean(
      (settled?.hand_capped && settled?.bankroll_capped) || settled?.cap_reason === 'both'
    )
    const isHandLimit = !isBoth && (settled?.cap_reason === 'hand_limit' || Boolean(settled?.hand_capped))
    return {
      status: 'capped' as const,
      label: isBoth ? '双重封顶' : isHandLimit ? '单手封顶' : '爆仓封顶',
      ratio: 100,
      barClass: isHandLimit
        ? 'bg-gradient-to-r from-amber-500 to-amber-300'
        : 'bg-gradient-to-r from-rose-500 to-rose-400',
      badgeClass: isHandLimit
        ? 'bg-amber-500/20 text-amber-200 border-amber-400/60'
        : 'bg-rose-500/20 text-rose-300 border-rose-500/50',
      hint: isBoth
        ? '本局同时触发单手盈利上限与庄家爆仓封顶'
        : isHandLimit
          ? '本局触发房间单手盈利上限'
          : '本局庄家资金耗尽，按比例结算',
    }
  }
  return {
    status: exposure.level,
    label: exposure.badgeLabel,
    ratio: exposure.pressureRatio,
    barClass: exposure.barClass,
    badgeClass: exposure.badgeClass,
    hint: exposure.summaryHint,
  }
})

const qualifyBadge = computed(() => {
  if (props.state.phase === 'SHOWDOWN' && props.state.last_settlement) {
    const settled = props.state.last_settlement
    const allFolded =
      settled.players.length > 0 &&
      settled.players.every((p) => p.action === 'fold' || p.action === 'timeout_fold' || p.result_code === 'fold')
    if (allFolded) {
      return { text: '全员弃牌收池', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-400/50' }
    }
    return settled.dealer_qualified
      ? { text: '本局够格', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50' }
      : { text: '不够格·退加注', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/50' }
  }
  return { text: '需 ≥ A-K', cls: 'bg-slate-800/90 text-amber-200/90 border-amber-400/30' }
})
</script>

<template>
  <aside class="table-side-panel h-full flex flex-col border-r border-amber-400/15 overflow-y-auto thin-scrollbar p-3.5 gap-3.5">
    <!-- Section 1: Session Metrics & P&L Trend -->
    <section class="side-card rounded-2xl p-3.5 shrink-0">
      <div class="flex items-center justify-between mb-2.5">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          本场牌桌数据
        </h3>
        <span class="text-[10px] font-mono px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
          第 {{ state.round_seq }} 局
        </span>
      </div>

      <div class="grid grid-cols-2 gap-2">
        <div class="rounded-xl bg-black/35 border border-white/5 px-2.5 py-2">
          <div class="text-[10px] text-slate-400">当前总底池</div>
          <div class="text-sm font-mono font-black text-amber-300 mt-0.5 flex items-center gap-1">
            <span class="text-xs">🪙</span>
            <AnimatedNumber :value="totalTablePot" />
          </div>
        </div>
        <div class="rounded-xl bg-black/35 border border-white/5 px-2.5 py-2">
          <div class="text-[10px] text-slate-400">在座闲家</div>
          <div class="text-sm font-mono font-black text-emerald-300 mt-0.5">
            {{ occupiedPlayerCount }} <span class="text-[11px] text-slate-500 font-semibold">/ {{ state.rules.max_players }}</span>
          </div>
        </div>
        <div class="rounded-xl bg-black/35 border border-white/5 px-2.5 py-2">
          <div class="text-[10px] text-slate-400">本场个人盈亏</div>
          <div
            class="text-sm font-mono font-black mt-0.5"
            :class="sessionNetProfit > 0 ? 'text-emerald-300' : sessionNetProfit < 0 ? 'text-rose-300' : 'text-slate-200'"
          >
            <AnimatedNumber :value="sessionNetProfit" signed />
          </div>
        </div>
        <div class="rounded-xl bg-black/35 border border-white/5 px-2.5 py-2">
          <div class="text-[10px] text-slate-400">本场胜率</div>
          <div class="text-sm font-mono font-black text-sky-300 mt-0.5">
            <template v-if="sessionWinRate !== null">
              {{ sessionWinRate }}%
              <span class="text-[10px] text-slate-400 font-normal">({{ sessionWins }}/{{ sessionRounds.length }})</span>
            </template>
            <span v-else class="text-xs text-slate-500 font-normal">待参战</span>
          </div>
        </div>
      </div>

      <!-- Mini P&L Sparkline -->
      <div class="mt-2.5 rounded-xl bg-black/30 border border-white/5 px-2.5 py-2">
        <div class="flex items-center justify-between text-[10px] text-slate-400 mb-1">
          <span>个人盈亏趋势</span>
          <span v-if="sessionRounds.length > 0" class="font-mono text-slate-500">近 {{ Math.min(sessionRounds.length, 12) }} 局</span>
        </div>
        <div v-if="sparklineData" class="w-full">
          <svg :viewBox="`0 0 ${sparklineData.width} ${sparklineData.height}`" class="w-full h-14 overflow-visible">
            <defs>
              <linearGradient id="pnl-grad-up" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#34d399" stop-opacity="0.35" />
                <stop offset="100%" stop-color="#34d399" stop-opacity="0" />
              </linearGradient>
              <linearGradient id="pnl-grad-down" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#fb7185" stop-opacity="0.32" />
                <stop offset="100%" stop-color="#fb7185" stop-opacity="0" />
              </linearGradient>
            </defs>
            <!-- Zero line -->
            <line
              x1="4"
              :y1="sparklineData.zeroY"
              :x2="sparklineData.width - 4"
              :y2="sparklineData.zeroY"
              stroke="rgba(148,163,184,0.22)"
              stroke-dasharray="3 3"
              stroke-width="1"
            />
            <polygon
              :points="sparklineData.area"
              :fill="sparklineData.positive ? 'url(#pnl-grad-up)' : 'url(#pnl-grad-down)'"
            />
            <polyline
              fill="none"
              :stroke="sparklineData.positive ? '#34d399' : '#fb7185'"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              :points="sparklineData.polyline"
            />
            <circle
              :cx="sparklineData.last.x"
              :cy="sparklineData.last.y"
              r="3.2"
              :fill="sparklineData.positive ? '#6ee7b7' : '#fda4af'"
            />
          </svg>
        </div>
        <div v-else class="h-10 flex items-center justify-center text-[11px] text-slate-500">
          首局结算后实时绘制盈亏曲线
        </div>
      </div>
    </section>

    <!-- Section 2: Live Paytable with Current Hand Highlight -->
    <section class="side-card rounded-2xl p-3.5 shrink-0 flex flex-col">
      <div class="flex items-center justify-between mb-2">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          加注赔率速查
        </h3>
        <button
          class="text-[10px] text-amber-300/80 hover:text-amber-200 underline underline-offset-2 transition-colors"
          @click="$emit('openPaytable')"
        >
          完整说明
        </button>
      </div>

      <!-- Current hand highlight callout -->
      <div
        v-if="activeHandRank"
        class="mb-2 px-2.5 py-1.5 rounded-xl bg-gradient-to-r from-amber-500/20 via-amber-400/10 to-emerald-500/15 border border-amber-400/50 flex items-center justify-between gap-2"
      >
        <div class="min-w-0">
          <div class="text-[10px] text-amber-200/80">当前命中牌型</div>
          <div class="text-xs font-black text-gold-gradient truncate">{{ activeHandRank }}</div>
        </div>
        <div v-if="projectedWinProfit !== null" class="text-right shrink-0">
          <div class="text-[9px] text-slate-400 leading-tight">
            胜出预计净利
            <span class="block text-[8px] text-amber-200/75">庄家够格且胜出</span>
          </div>
          <div class="text-xs font-mono font-black text-emerald-300">+{{ projectedWinProfit.toLocaleString() }}</div>
        </div>
      </div>

      <div class="space-y-1">
        <div
          v-for="row in state.rules.paytable"
          :key="row.category"
          class="flex items-center justify-between px-2.5 py-1.5 rounded-xl text-xs transition-all duration-300 border"
          :class="
            isRowMatched(row)
              ? 'bg-gradient-to-r from-amber-500/25 via-amber-400/15 to-amber-500/5 border-amber-400/70 shadow-[0_0_16px_rgba(251,191,36,0.22)] scale-[1.01]'
              : 'bg-black/20 border-transparent hover:bg-white/[0.03] hover:border-white/5'
          "
        >
          <div class="flex items-center gap-1.5 min-w-0">
            <span
              class="w-1.5 h-1.5 rounded-full shrink-0"
              :class="
                isRowMatched(row)
                  ? 'bg-amber-300 shadow-[0_0_8px_#fde047] animate-pulse'
                  : row.multiplier >= 20
                    ? 'bg-amber-500/70'
                    : row.multiplier >= 4
                      ? 'bg-emerald-400/60'
                      : 'bg-slate-600'
              "
            />
            <span
              class="truncate"
              :class="isRowMatched(row) ? 'font-black text-amber-100' : 'text-slate-200 font-medium'"
            >
              {{ row.name_zh }}
            </span>
            <span
              v-if="isRowMatched(row)"
              class="text-[9px] px-1.5 py-px rounded bg-amber-400 text-slate-950 font-black shrink-0"
            >
              当前
            </span>
          </div>
          <span
            class="font-mono font-black shrink-0"
            :class="
              isRowMatched(row)
                ? 'text-amber-300 text-sm'
                : row.multiplier >= 20
                  ? 'text-amber-300'
                  : row.multiplier >= 4
                    ? 'text-emerald-300'
                    : 'text-slate-300'
            "
          >
            {{ row.multiplier }}:1
          </span>
        </div>
      </div>
    </section>

    <!-- Section 3: Dealer Qualification & Cap Risk Monitor -->
    <section class="side-card rounded-2xl p-3.5 shrink-0 space-y-2.5">
      <div class="flex items-center justify-between">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          够格与风控速览
        </h3>
        <span class="text-[10px] px-2 py-0.5 rounded-full border font-bold" :class="qualifyBadge.cls">
          {{ qualifyBadge.text }}
        </span>
      </div>

      <div class="rounded-xl bg-black/30 border border-white/5 p-2.5 space-y-2 text-[11px]">
        <div class="flex items-center justify-between gap-2">
          <span class="text-slate-400">庄家够格线</span>
          <span class="text-amber-200 font-semibold text-right">{{ state.rules.dealer_qualify_rule }}</span>
        </div>
        <div class="flex items-center justify-between gap-2">
          <span class="text-slate-400">跟注加注倍率</span>
          <span class="font-mono text-emerald-300 font-bold">{{ state.rules.call_bet_multiplier }}× 底注</span>
        </div>
        <div class="flex items-center justify-between gap-2">
          <span class="text-slate-400">底注余额门槛</span>
          <span class="font-mono text-slate-200 font-semibold">≥ {{ state.rules.min_balance_multiplier_for_ante }}× 底注</span>
        </div>
      </div>

      <!-- Dealer Bankroll Risk Bar & Real-Time Exposure -->
      <div class="rounded-xl bg-black/30 border border-white/5 p-2.5 space-y-2">
        <div class="flex items-center justify-between text-[11px]">
          <span class="text-slate-300 font-semibold">
            {{ state.my_role === 'dealer' ? '🛡️ 坐庄实时风险敞口' : '庄家爆仓风控' }}
          </span>
          <span class="text-[10px] px-1.5 py-0.5 rounded-md border font-bold" :class="dealerRisk.badgeClass">
            {{ dealerRisk.label }}
          </span>
        </div>
        <div class="h-1.5 rounded-full bg-slate-800/90 overflow-hidden">
          <div
            class="h-full rounded-full transition-all duration-700"
            :class="dealerRisk.barClass"
            :style="{ width: `${dealerRisk.ratio}%` }"
          />
        </div>

        <!-- Dedicated Human Dealer Real-Time Exposure KPI Grid -->
        <div
          v-if="state.my_role === 'dealer' && liveDealerExposure.level !== 'empty'"
          class="grid grid-cols-2 gap-1.5 pt-0.5"
        >
          <div class="rounded-lg bg-black/35 border border-white/5 px-2 py-1.5">
            <div class="text-[9px] text-slate-400">
              {{ liveDealerExposure.isProjectedWaiting ? '预估常规 (1:1)' : '常规敞口 (1:1)' }}
            </div>
            <div
              class="text-xs font-mono font-black mt-0.5"
              :class="liveDealerExposure.regularNetLoss > 0 ? 'text-amber-300' : 'text-emerald-300'"
            >
              {{
                liveDealerExposure.regularNetLoss > 0
                  ? `-${liveDealerExposure.regularNetLoss.toLocaleString()}`
                  : '0'
              }}
            </div>
          </div>
          <div class="rounded-lg bg-black/35 border border-white/5 px-2 py-1.5">
            <div class="text-[9px] text-slate-400">
              {{
                liveDealerExposure.cappedByHandLimit
                  ? '封顶最高赔付'
                  : liveDealerExposure.canBustOnExtreme
                    ? '最高 (爆仓限)'
                    : '最高理论赔付'
              }}
            </div>
            <div
              class="text-xs font-mono font-black mt-0.5"
              :class="liveDealerExposure.actualMaxNetLoss > 0 ? 'text-rose-300' : 'text-emerald-300'"
            >
              {{
                liveDealerExposure.actualMaxNetLoss > 0
                  ? `-${liveDealerExposure.actualMaxNetLoss.toLocaleString()}`
                  : '0'
              }}
            </div>
          </div>
          <div class="rounded-lg bg-black/35 border border-white/5 px-2 py-1.5">
            <div class="text-[9px] text-slate-400">已锁弃牌收益</div>
            <div class="text-xs font-mono font-black text-emerald-300 mt-0.5">
              +{{ liveDealerExposure.lockedFoldGain.toLocaleString() }}
            </div>
          </div>
          <div class="rounded-lg bg-black/35 border border-white/5 px-2 py-1.5">
            <div class="text-[9px] text-slate-400">下庄安全余量</div>
            <div
              class="text-xs font-mono font-black mt-0.5"
              :class="liveDealerExposure.thresholdCushion >= 0 ? 'text-emerald-300' : 'text-rose-300'"
            >
              {{ liveDealerExposure.thresholdCushion >= 0 ? '+' : '' }}{{ liveDealerExposure.thresholdCushion.toLocaleString() }}
            </div>
          </div>
        </div>

        <p class="text-[10px] text-slate-400 leading-relaxed">
          {{ dealerRisk.hint }}；{{ state.rules.dealer_cap_rule }}。
        </p>
      </div>
    </section>
  </aside>
</template>
