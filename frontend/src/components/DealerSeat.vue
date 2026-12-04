<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type {
  DealerSeat,
  RoundSettlementInfo,
  ShowdownPresentation,
  TableReactionEvent,
} from '../types/game'
import { analyzeHand } from '../utils/handSort'
import AnimatedNumber from './AnimatedNumber.vue'
import PlayingCard from './PlayingCard.vue'

const props = withDefaults(
  defineProps<{
    dealer: DealerSeat | null
    dealerMinChips: number
    myRole: 'dealer' | 'player' | null
    phase: string
    canStart: boolean
    settlement: RoundSettlementInfo | null
    showdownState?: ShowdownPresentation | null
    autoSort?: boolean
    pendingAction?: string | null
    reaction?: TableReactionEvent | null
    povMode?: 'classic' | 'dealer-bottom'
    controlsInActionBar?: boolean
  }>(),
  {
    autoSort: true,
    showdownState: null,
    pendingAction: null,
    reaction: null,
    povMode: 'classic',
    controlsInActionBar: false,
  }
)

const isDealerBottom = computed(() => props.povMode === 'dealer-bottom')
const isActionPending = computed(() => props.pendingAction !== null)

defineEmits<{
  sitDealer: []
  leaveSeat: []
  startRound: []
  summonBotDealer: []
  dismissBotDealer: []
}>()

const avatarChar = computed(() => (props.dealer?.nickname?.trim()?.[0] ?? '?').toUpperCase())
const inShowdown = computed(() => props.phase === 'SHOWDOWN' && Boolean(props.settlement))
const qualifyRevealed = computed(() => {
  if (!inShowdown.value) return false
  if (props.showdownState?.active) return props.showdownState.qualifyRevealed
  return true
})
const resultRevealed = computed(() => {
  if (!inShowdown.value) return false
  if (props.showdownState?.active) return props.showdownState.dealerResultRevealed
  return true
})
const isCollectingChips = computed(
  () => Boolean(props.showdownState?.active && props.showdownState.stage === 'collect')
)
const dealerWon = computed(() =>
  Boolean(resultRevealed.value && props.settlement && props.settlement.dealer_net_profit > 0)
)
const capBadgeLabel = computed(() => {
  const s = props.settlement
  if (!s?.dealer_capped) return null
  if ((s.hand_capped && s.bankroll_capped) || s.cap_reason === 'both') return '单手+爆仓封顶'
  return s.cap_reason === 'hand_limit' || s.hand_capped ? '单手封顶' : '爆仓封顶'
})

// Delay auto-sorting dealer cards at SHOWDOWN until the sequencer signals dealerSorted
const fallbackSorted = ref(false)
let sortTimer: number | null = null

function clearSortTimer() {
  if (sortTimer !== null) {
    window.clearTimeout(sortTimer)
    sortTimer = null
  }
}

watch(
  [() => props.phase, () => props.dealer?.cards.join(',') ?? '', () => props.showdownState?.active ?? false],
  ([phase, , sequencerActive]) => {
    if (sequencerActive) {
      clearSortTimer()
      return
    }
    const cards = props.dealer?.cards ?? []
    const allFaceUp = cards.length === 5 && cards.every((c) => Boolean(c && c.length === 2))
    if (phase !== 'SHOWDOWN' || !allFaceUp) {
      clearSortTimer()
      fallbackSorted.value = false
      return
    }
    if (!fallbackSorted.value && sortTimer === null) {
      sortTimer = window.setTimeout(() => {
        fallbackSorted.value = true
        sortTimer = null
      }, 1150)
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  clearSortTimer()
})

const showdownSorted = computed(() =>
  props.showdownState?.active ? props.showdownState.dealerSorted : fallbackSorted.value
)

const analyzedDealerHand = computed(() => analyzeHand(props.dealer?.cards ?? []))

const displayDealerCards = computed(() => {
  const cards = props.dealer?.cards ?? []
  const slots = cards.map((code, idx) => ({ slotId: idx, code }))
  if (
    props.autoSort &&
    showdownSorted.value &&
    props.phase === 'SHOWDOWN' &&
    analyzedDealerHand.value.category !== null
  ) {
    const byCode = new Map(slots.map((item) => [item.code, item]))
    const ordered: { slotId: number; code: string | null }[] = []
    for (const c of analyzedDealerHand.value.sortedCards) {
      const found = byCode.get(c)
      if (found) ordered.push(found)
    }
    if (ordered.length === slots.length) {
      return ordered
    }
  }
  return slots
})
const isAllPlayersFolded = computed(() => {
  const s = props.settlement
  if (!s || s.players.length === 0) return false
  return s.players.every((p) => p.action === 'fold' || p.action === 'timeout_fold' || p.result_code === 'fold')
})
</script>

<template>
  <div class="flex flex-col items-center w-full">
    <div
      class="relative w-full max-w-[min(44rem,100%)] rounded-3xl px-3.5 sm:px-6 py-3.5 sm:py-4 transition-all duration-500 backdrop-blur-md"
      :class="
        dealer
          ? [
              isDealerBottom
                ? 'bg-gradient-to-t from-black/95 via-slate-950/92 to-slate-900/92 border border-amber-400/75 shadow-[0_-14px_45px_rgba(251,191,36,0.16),0_18px_45px_rgba(0,0,0,0.65)] gold-border'
                : 'bg-gradient-to-b from-slate-900/92 via-slate-950/92 to-black/90 border border-amber-400/60 shadow-[0_20px_50px_rgba(0,0,0,0.6)] gold-border',
              dealerWon ? (isDealerBottom ? 'dealer-pov-win-glow' : 'animate-glow-pulse') : '',
            ]
          : 'bg-slate-950/35 border-2 border-dashed border-amber-400/45 shadow-inner'
      "
    >
      <!-- Subtle top inner brass accent -->
      <div
        v-if="dealer"
        class="pointer-events-none absolute inset-x-10 top-0 h-px bg-gradient-to-r from-transparent via-amber-200/80 to-transparent"
      />
      <!-- Crown tab -->
      <div
        class="absolute -top-3.5 left-1/2 -translate-x-1/2 px-3.5 py-0.5 rounded-full text-[11px] font-black tracking-[0.26em] shadow-lg whitespace-nowrap"
        :class="
          dealer
            ? isDealerBottom
              ? 'bg-gradient-to-r from-amber-100 via-amber-300 to-amber-500 text-slate-950 shadow-[0_0_22px_rgba(251,191,36,0.55)]'
              : 'bg-gradient-to-r from-amber-200 via-amber-400 to-amber-600 text-slate-950 shadow-amber-500/40'
            : 'bg-slate-900 text-amber-300/85 border border-amber-500/45'
        "
      >
        {{ isDealerBottom && dealer ? '👑 MY BANK · 我正在坐庄' : '👑 DEALER · 庄家席' }}
      </div>

      <!-- Floating Reaction Bubble -->
      <Transition name="toast">
        <div
          v-if="reaction"
          :key="reaction.id"
          class="pointer-events-none absolute -top-9 right-4 z-30 flex items-center gap-1.5 px-3 py-1 rounded-full bg-slate-950/95 border border-amber-300/70 text-xs font-bold text-amber-100 shadow-[0_8px_24px_rgba(0,0,0,0.65)] animate-pop-in"
        >
          <span class="text-sm leading-none">{{ reaction.emoji }}</span>
          <span class="whitespace-nowrap">{{ reaction.text }}</span>
        </div>
      </Transition>

      <!-- Empty dealer seat -->
      <div v-if="!dealer" class="flex flex-col items-center gap-3 pt-2 pb-1">
        <div class="text-xs tracking-widest text-amber-200/80 font-semibold">庄家席 · 空缺</div>
        <div class="flex flex-wrap items-center justify-center gap-2">
          <button
            v-if="!myRole || (myRole === 'player' && phase === 'WAITING')"
            :disabled="isActionPending"
            class="btn btn-gold px-4 py-2 rounded-xl font-extrabold text-xs sm:text-sm disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('sitDealer')"
          >
            {{
              pendingAction === 'sit_dealer'
                ? '抢庄提交中…'
                : `${myRole === 'player' ? '换位抢庄' : '抢庄入座'}（需 ≥ ${dealerMinChips.toLocaleString()} 筹码）`
            }}
          </button>
          <button
            v-if="phase === 'WAITING'"
            :disabled="isActionPending"
            class="btn btn-cyan px-4 py-2 rounded-xl font-bold text-xs sm:text-sm disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('summonBotDealer')"
          >
            {{ pendingAction === 'summon_bot_dealer' ? '🤖 召唤中…' : '🤖 召唤 AI 荷官' }}
          </button>
        </div>
        <div v-if="myRole === 'player' && phase === 'WAITING'" class="text-xs text-slate-400 text-center">
          可直接点击上方「换位抢庄」接任庄家，或召唤 AI 荷官开局
        </div>
        <div v-else-if="myRole" class="text-xs text-slate-400 text-center">
          可召唤 AI 荷官单人开局，或等待 ≥ {{ dealerMinChips.toLocaleString() }} 筹码的玩家抢庄
        </div>
      </div>

      <div v-else class="flex flex-col items-center gap-2.5 pt-1">
        <div class="w-full flex items-center justify-between gap-2">
          <div class="flex items-center gap-2.5 min-w-0">
            <div class="relative shrink-0">
              <div
                class="w-10 h-10 sm:w-11 sm:h-11 rounded-full bg-gradient-to-br from-amber-300 via-amber-500 to-orange-700 flex items-center justify-center font-black text-slate-950 text-base sm:text-lg ring-2 ring-amber-200/70 shadow-lg shadow-amber-500/30"
              >
                <span v-if="dealer.is_bot">🤖</span>
                <span v-else>{{ avatarChar }}</span>
              </div>
              <span
                class="absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full border-2 border-slate-900"
                :class="dealer.online ? 'bg-emerald-400' : 'bg-slate-500'"
                :title="dealer.online ? '在线' : '离线'"
              />
            </div>
            <div class="min-w-0">
              <div class="flex items-center gap-1.5">
                <span class="font-bold text-white text-sm sm:text-base truncate">{{ dealer.nickname }}</span>
                <span
                  v-if="dealer.is_bot"
                  class="px-1 py-px rounded bg-cyan-500/20 border border-cyan-400/50 text-cyan-300 text-[9px] font-black"
                >
                  AI
                </span>
                <span
                  v-if="dealer.leave_after_round"
                  class="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-400/40"
                >
                  本局后下庄
                </span>
              </div>
              <div class="text-[11px] text-amber-200/60">{{ myRole === 'dealer' ? '你正在坐庄' : '本桌庄家' }}</div>
            </div>
          </div>
          <div
            class="text-amber-300 font-mono font-black text-sm sm:text-base px-2.5 sm:px-3 py-1 rounded-xl bg-black/30 border shrink-0 transition-all duration-300"
            :class="
              isCollectingChips
                ? 'border-emerald-400/80 shadow-[0_0_20px_rgba(52,211,153,0.45)] scale-105'
                : 'border-amber-400/20'
            "
          >
            🪙 <AnimatedNumber :value="dealer.chips" />
          </div>
        </div>

        <!-- Dealer Cards (enlarged, container-responsive) -->
        <div
          v-if="dealer.cards.length > 0"
          class="flex flex-col items-center gap-2 my-1 w-full"
          :style="isDealerBottom ? { '--deal-y': '-85px', '--deal-rot': '-14deg' } : undefined"
        >
          <TransitionGroup
            tag="div"
            name="card-reorder"
            class="flex items-center justify-center dealer-cards-row pt-1.5"
          >
            <PlayingCard
              v-for="item in displayDealerCards"
              :key="item.slotId"
              :code="item.code"
              size="dealer"
              :deal-index="item.slotId"
              :instant-flip="phase === 'SHOWDOWN'"
              :suspense="Boolean(phase === 'SHOWDOWN' && item.slotId === 4 && showdownState?.dealerFifthSuspense)"
              :highlight="dealerWon"
              :emphasized="
                (phase === 'ACTION' && item.slotId === 0 && Boolean(item.code)) ||
                (showdownSorted &&
                  phase === 'SHOWDOWN' &&
                  Boolean(item.code && analyzedDealerHand.keyCards.has(item.code)))
              "
              :badge="phase === 'ACTION' && item.slotId === 0 ? '明牌' : undefined"
            />
          </TransitionGroup>
          <span
            v-if="phase === 'ACTION'"
            class="text-[10px] sm:text-[11px] tracking-widest text-amber-200/75 bg-black/30 px-2.5 py-0.5 rounded-full border border-amber-400/20"
          >
            1 张明牌 · 4 张暗牌（摊牌后翻开）
          </span>
          <span
            v-else-if="phase === 'SHOWDOWN' && showdownState?.active && !qualifyRevealed"
            class="text-[10px] sm:text-[11px] tracking-widest px-2.5 py-0.5 rounded-full border transition-colors"
            :class="
              showdownState.dealerFifthSuspense
                ? 'text-amber-200 bg-amber-500/20 border-amber-400/60 animate-pulse'
                : 'text-emerald-100/80 bg-black/30 border-emerald-400/25'
            "
          >
            {{
              showdownState.dealerFifthSuspense
                ? '✨ 关键第 5 张 · 检验庄家是否够格 (≥ A-K)…'
                : `庄家逐张开牌 (${showdownState.dealerRevealedCount}/5)…`
            }}
          </span>
        </div>
        <div v-else class="flex items-center justify-center dealer-cards-row my-1 pt-1.5">
          <span
            v-for="i in 5"
            :key="i"
            class="dealer-card-size border border-dashed border-amber-300/20 bg-black/15 flex items-center justify-center text-amber-300/15 font-serif"
          >
            ♠
          </span>
        </div>

        <!-- Showdown Dealer Summary (staggered: qualification stamp first, net profit + cap badge at summary) -->
        <div v-if="qualifyRevealed && settlement" class="flex flex-wrap items-center justify-center gap-2 text-xs">
          <span
            class="px-2.5 py-1 rounded-full font-bold border animate-stamp-in"
            :class="
              isAllPlayersFolded || settlement.dealer_qualified
                ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/50 shadow-[0_0_16px_rgba(16,185,129,0.28)]'
                : 'bg-amber-500/15 text-amber-200 border-amber-400/50 shadow-[0_0_14px_rgba(251,191,36,0.2)]'
            "
          >
            {{
              isAllPlayersFolded
                ? `✓ ${settlement.dealer_hand_rank_zh} · 全员弃牌收池`
                : `${settlement.dealer_qualified ? '✓' : '⚠'} ${settlement.dealer_hand_rank_zh} · ${settlement.dealer_qualified ? '够格' : '不够格 (<A-K)'}`
            }}
          </span>
          <span
            v-if="resultRevealed"
            class="font-mono font-black text-sm px-2 py-0.5 rounded-lg animate-float-up"
            :class="settlement.dealer_net_profit >= 0 ? 'text-emerald-300 bg-emerald-500/15' : 'text-rose-300 bg-rose-500/15'"
          >
            {{ settlement.dealer_net_profit >= 0 ? '+' : '' }}{{ settlement.dealer_net_profit.toLocaleString() }}
          </span>
          <span
            v-if="resultRevealed && capBadgeLabel"
            class="px-2 py-0.5 rounded border font-bold animate-stamp-in"
            :class="
              settlement.cap_reason === 'hand_limit'
                ? 'bg-amber-500/25 border-amber-400 text-amber-200'
                : 'bg-rose-600/30 border-rose-500 text-rose-200 animate-shake'
            "
          >
            {{ capBadgeLabel }}
          </span>
        </div>

        <!-- Dealer Controls (hidden when bottom ActionBar hosts the Dealer Console) -->
        <div v-if="myRole === 'dealer' && !controlsInActionBar" class="flex items-center gap-2 mt-1">
          <button
            v-if="phase === 'WAITING'"
            :disabled="!canStart || isActionPending"
            class="btn px-5 py-2 rounded-xl text-xs font-extrabold disabled:opacity-55 disabled:cursor-not-allowed disabled:animate-none"
            :class="canStart && !isActionPending ? 'btn-emerald animate-glow-pulse' : 'bg-slate-700/80 text-slate-400'"
            @click="$emit('startRound')"
          >
            {{ pendingAction === 'start_round' ? '发牌提交中…' : '▶ 立即开始发牌' }}
          </button>
          <button
            :disabled="isActionPending"
            class="btn btn-danger-ghost px-3 py-2 rounded-xl text-xs font-semibold disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('leaveSeat')"
          >
            {{
              pendingAction === 'leave_seat'
                ? '处理中…'
                : phase === 'WAITING'
                  ? '下庄离座'
                  : dealer.leave_after_round
                    ? '已预约下庄'
                    : '本局后下庄'
            }}
          </button>
        </div>

        <!-- Bot Dealer Controls -->
        <div v-else-if="dealer.is_bot" class="flex flex-wrap items-center justify-center gap-2 mt-1">
          <button
            v-if="phase === 'WAITING'"
            :disabled="isActionPending"
            class="btn btn-gold px-3.5 py-1.5 rounded-lg text-xs font-extrabold disabled:opacity-55 disabled:cursor-not-allowed"
            @click="$emit('sitDealer')"
          >
            {{
              pendingAction === 'sit_dealer'
                ? '抢庄提交中…'
                : myRole === 'player'
                  ? '👑 换位顶替 AI 抢庄'
                  : '👑 顶替 AI 抢庄'
            }}
          </button>
          <button
            :disabled="dealer.leave_after_round || isActionPending"
            class="btn btn-danger-ghost px-3 py-1.5 rounded-lg text-xs font-semibold disabled:opacity-50 disabled:cursor-not-allowed"
            @click="$emit('dismissBotDealer')"
          >
            {{
              pendingAction === 'dismiss_bot_dealer'
                ? '处理中…'
                : phase === 'WAITING'
                  ? '请离 AI 荷官'
                  : dealer.leave_after_round
                    ? '已预约下庄'
                    : '本局后请离 AI'
            }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
