<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { PlayerSeat, PlayerSettlementInfo, TableReactionEvent } from '../types/game'
import { analyzeHand } from '../utils/handSort'
import AnimatedNumber from './AnimatedNumber.vue'
import ChipStack from './ChipStack.vue'
import PlayingCard from './PlayingCard.vue'

const props = withDefaults(
  defineProps<{
    seatNo: number
    seat: PlayerSeat | null
    isSelf: boolean
    canSit: boolean
    phase: string
    settlementInfo: PlayerSettlementInfo | null
    spotlit?: boolean
    cardSize?: 'sm' | 'md'
    autoSort?: boolean
    pendingAction?: string | null
    reaction?: TableReactionEvent | null
    opponentTop?: boolean
  }>(),
  {
    cardSize: 'sm',
    autoSort: true,
    spotlit: false,
    pendingAction: null,
    reaction: null,
    opponentTop: false,
  }
)

const isActionPending = computed(() => props.pendingAction !== null)

defineEmits<{
  sitPlayer: [seatNo: number]
  addBotPlayer: [seatNo: number]
  removeBotPlayer: [seatNo: number]
}>()

const AVATAR_GRADIENTS = [
  'from-rose-500 to-orange-400',
  'from-sky-500 to-indigo-500',
  'from-emerald-500 to-teal-400',
  'from-fuchsia-500 to-purple-500',
  'from-amber-500 to-yellow-300',
  'from-cyan-500 to-blue-500',
]
const avatarGradient = computed(() => AVATAR_GRADIENTS[(props.seatNo - 1) % AVATAR_GRADIENTS.length])
const avatarChar = computed(() => (props.seat?.nickname?.trim()?.[0] ?? '?').toUpperCase())

const isBotImmediateLeave = computed(() => {
  const s = props.seat
  if (!s) return true
  return (
    props.phase === 'WAITING' ||
    !s.in_round ||
    (props.phase === 'BETTING' && s.ante === 0)
  )
})

/** Seat is currently expected to act (betting or deciding). */
const isThinking = computed(() => {
  const s = props.seat
  if (!s || !s.in_round) return false
  if (props.phase === 'BETTING') return s.ante === 0
  if (props.phase === 'ACTION') return s.ante > 0 && s.action === null
  return false
})

const isFolded = computed(() => {
  const s = props.seat
  if (!s) return false
  return s.action === 'fold' || s.action === 'timeout_fold' || props.settlementInfo?.result_code === 'fold'
})

const outcome = computed<'win' | 'lose' | 'push' | null>(() => {
  if (props.phase !== 'SHOWDOWN' || !props.settlementInfo) return null
  const p = props.settlementInfo
  if (p.result_code === 'push' || p.net_profit === 0) return 'push'
  return p.net_profit > 0 ? 'win' : 'lose'
})

// Delay sorting other players' cards at SHOWDOWN until their 3D flip finishes; self sorts immediately
const showdownSorted = ref(false)
let sortTimer: number | null = null

function clearSortTimer() {
  if (sortTimer !== null) {
    window.clearTimeout(sortTimer)
    sortTimer = null
  }
}

watch(
  [() => props.phase, () => props.isSelf, () => props.seat?.cards.join(',') ?? ''],
  ([phase, isSelf]) => {
    const cards = props.seat?.cards ?? []
    const allFaceUp = cards.length === 5 && cards.every((c) => Boolean(c && c.length === 2))
    if (!allFaceUp) {
      clearSortTimer()
      showdownSorted.value = false
      return
    }
    if (isSelf) {
      clearSortTimer()
      showdownSorted.value = true
      return
    }
    if (phase === 'SHOWDOWN') {
      if (!showdownSorted.value && sortTimer === null) {
        sortTimer = window.setTimeout(() => {
          showdownSorted.value = true
          sortTimer = null
        }, 480)
      }
    } else {
      clearSortTimer()
      showdownSorted.value = false
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  clearSortTimer()
})

const analyzedSeatHand = computed(() => analyzeHand(props.seat?.cards ?? []))

const displaySeatCards = computed(() => {
  const cards = props.seat?.cards ?? []
  const slots = cards.map((code, idx) => ({ slotId: idx, code }))
  if (props.autoSort && showdownSorted.value && analyzedSeatHand.value.category !== null) {
    const byCode = new Map(slots.map((item) => [item.code, item]))
    const ordered: { slotId: number; code: string | null }[] = []
    for (const c of analyzedSeatHand.value.sortedCards) {
      const found = byCode.get(c)
      if (found) ordered.push(found)
    }
    if (ordered.length === slots.length) {
      return ordered
    }
  }
  return slots
})

const statusBadge = computed(() => {
  const s = props.seat
  if (!s) return null
  if (props.phase === 'WAITING') {
    return s.is_ready
      ? { text: '✓ 已准备', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-400/40' }
      : { text: '未准备', cls: 'bg-slate-700/60 text-slate-300 border-slate-600/60' }
  }
  if (!s.in_round) {
    return { text: '观战等下局', cls: 'bg-slate-700/60 text-slate-300 border-slate-600/60' }
  }
  if (props.phase === 'BETTING') {
    return s.ante > 0
      ? { text: '已下底注', cls: 'bg-amber-500/20 text-amber-300 border-amber-400/40' }
      : { text: '下注中…', cls: 'bg-sky-500/20 text-sky-300 border-sky-400/40 animate-pulse' }
  }
  if (props.phase === 'ACTION') {
    if (s.action === 'call') return { text: '已加注', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-400/40' }
    if (s.action === 'fold' || s.action === 'timeout_fold') return { text: '已弃牌', cls: 'bg-rose-500/20 text-rose-300 border-rose-400/40' }
    return { text: '思考中…', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/40 animate-pulse' }
  }
  if (props.phase === 'SHOWDOWN' && props.settlementInfo) {
    const p = props.settlementInfo
    if (p.result_code === 'fold') return { text: '弃牌', cls: 'bg-slate-700/60 text-slate-300 border-slate-600/60' }
    if (p.result_code === 'push') return { text: `${p.hand_rank_zh} · 平局`, cls: 'bg-sky-500/20 text-sky-300 border-sky-400/40' }
    if (p.net_profit > 0) return { text: `${p.hand_rank_zh} · 赢`, cls: 'bg-emerald-500/25 text-emerald-200 border-emerald-400/60' }
    return { text: `${p.hand_rank_zh} · 输`, cls: 'bg-rose-500/20 text-rose-300 border-rose-400/40' }
  }
  if (props.phase === 'SHOWDOWN' && !props.settlementInfo) {
    if (s.action === 'call') return { text: '待比牌…', cls: 'bg-amber-500/15 text-amber-200 border-amber-400/35' }
    if (s.action === 'fold' || s.action === 'timeout_fold') return { text: '已弃牌', cls: 'bg-slate-700/60 text-slate-300 border-slate-600/60' }
  }
  return null
})

const containerClass = computed(() => {
  if (!props.seat) {
    return 'bg-slate-950/25 border-2 border-dashed border-emerald-400/25 hover:border-amber-300/60 hover:bg-slate-950/40'
  }
  const base = props.isSelf
    ? 'bg-gradient-to-br from-emerald-950/95 via-emerald-900/80 to-slate-950/90 border border-amber-400/80 shadow-xl shadow-amber-500/10'
    : 'bg-gradient-to-br from-slate-900/85 to-slate-950/85 border border-emerald-600/30 shadow-lg shadow-black/40'
  if (props.spotlit) return `${base} seat-spotlight`
  if (outcome.value === 'win') return `${base} animate-win-glow`
  if (isThinking.value) return `${base} animate-glow-pulse`
  return base
})
</script>

<template>
  <div
    class="group relative rounded-2xl p-3 transition-all duration-500 flex flex-col justify-between min-h-[164px] backdrop-blur-sm"
    :class="[containerClass, outcome === 'lose' || (isFolded && phase !== 'WAITING') ? 'opacity-80' : '']"
  >
    <!-- "YOU" ribbon -->
    <span
      v-if="isSelf && seat"
      class="absolute -top-2.5 left-4 px-2 py-0.5 rounded-full text-[10px] font-black tracking-widest bg-gradient-to-r from-amber-300 to-amber-500 text-slate-950 shadow-md shadow-amber-500/40"
    >
      YOU
    </span>

    <!-- Floating Reaction Bubble -->
    <Transition name="toast">
      <div
        v-if="reaction"
        :key="reaction.id"
        class="pointer-events-none absolute right-3 z-30 flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-slate-950/95 border border-amber-300/70 text-[11px] font-bold text-amber-100 shadow-[0_8px_20px_rgba(0,0,0,0.65)] animate-pop-in"
        :class="opponentTop ? '-bottom-4' : '-top-8'"
      >
        <span class="text-sm leading-none">{{ reaction.emoji }}</span>
        <span class="whitespace-nowrap">{{ reaction.text }}</span>
      </div>
    </Transition>

    <!-- Empty seat -->
    <div v-if="!seat" class="flex-1 flex flex-col items-center justify-center gap-2.5">
      <div
        class="w-12 h-12 rounded-full border-2 border-dashed border-emerald-300/40 flex items-center justify-center text-emerald-200/60 text-xl transition-all duration-300 group-hover:border-amber-300/80 group-hover:text-amber-200 group-hover:scale-110 group-hover:rotate-90"
      >
        +
      </div>
      <span class="text-xs text-emerald-100/60 font-semibold tracking-wider">闲家 {{ seatNo }} 号位</span>
      <div class="flex flex-wrap items-center justify-center gap-2">
        <button
          v-if="canSit"
          :disabled="isActionPending"
          class="btn btn-emerald px-4 py-1.5 rounded-xl text-xs font-extrabold disabled:opacity-55 disabled:cursor-not-allowed"
          @click="$emit('sitPlayer', seatNo)"
        >
          {{ pendingAction === 'sit_player' ? '入座中…' : '入座' }}
        </button>
        <button
          :disabled="isActionPending"
          class="btn btn-cyan px-3 py-1.5 rounded-xl text-xs font-bold disabled:opacity-55 disabled:cursor-not-allowed"
          @click="$emit('addBotPlayer', seatNo)"
        >
          {{ pendingAction === 'add_bot_player' ? '添加中…' : '+ AI 牌手' }}
        </button>
      </div>
    </div>

    <!-- Occupied seat -->
    <template v-else>
      <div class="flex items-start justify-between gap-2">
        <div class="flex items-center gap-2.5 min-w-0">
          <!-- Avatar -->
          <div class="relative shrink-0">
            <div
              class="w-10 h-10 rounded-full bg-gradient-to-br flex items-center justify-center font-black text-white text-base shadow-md ring-2 transition-all duration-300"
              :class="[avatarGradient, isThinking ? 'ring-amber-300 scale-105' : isSelf ? 'ring-amber-400/80' : 'ring-white/15']"
            >
              <span v-if="seat.is_bot" class="text-lg">🤖</span>
              <span v-else>{{ avatarChar }}</span>
            </div>
            <span
              class="absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full border-2 border-slate-900"
              :class="seat.online ? 'bg-emerald-400' : 'bg-slate-500'"
            />
            <!-- Thinking spinner ring -->
            <svg v-if="isThinking" class="absolute -inset-1 w-12 h-12 animate-spin" viewBox="0 0 48 48" style="animation-duration: 1.4s">
              <circle cx="24" cy="24" r="22" fill="none" stroke="rgba(253,224,71,0.85)" stroke-width="2" stroke-linecap="round" stroke-dasharray="30 110" />
            </svg>
          </div>

          <div class="min-w-0">
            <div class="flex items-center gap-1.5">
              <span class="font-bold text-sm truncate" :class="isSelf ? 'text-amber-200' : 'text-white'">
                {{ seat.nickname }}
              </span>
              <span
                v-if="seat.is_bot"
                class="text-[9px] px-1 py-px rounded bg-cyan-500/20 border border-cyan-400/50 text-cyan-300 font-black shrink-0"
              >
                AI
              </span>
              <span
                v-if="seat.is_bot && seat.bot_persona_label"
                class="text-[9px] px-1.5 py-px rounded bg-amber-500/15 border border-amber-400/35 text-amber-200 font-bold shrink-0"
              >
                {{ seat.bot_persona_label }}
              </span>
            </div>
            <div class="flex items-center gap-1.5 text-xs font-mono mt-0.5">
              <span class="text-[10px] px-1 rounded bg-black/30 text-slate-400">#{{ seatNo }}</span>
              <span class="text-amber-300/95 font-bold">
                🪙 <AnimatedNumber :value="seat.chips" />
              </span>
            </div>
          </div>
        </div>

        <Transition name="swap" mode="out-in">
          <span
            v-if="statusBadge"
            :key="statusBadge.text"
            class="text-[11px] px-2 py-0.5 rounded-full font-bold shrink-0 border"
            :class="statusBadge.cls"
          >
            {{ statusBadge.text }}
          </span>
        </Transition>
      </div>

      <!-- Cards row -->
      <TransitionGroup
        v-if="seat.cards.length > 0"
        tag="div"
        name="card-reorder"
        class="flex items-center justify-center my-2.5"
        :class="cardSize === 'md' ? 'gap-1.5 sm:gap-2' : 'gap-1'"
        :style="opponentTop ? { '--deal-y': '150px', '--deal-rot': '16deg' } : undefined"
      >
        <PlayingCard
          v-for="item in displaySeatCards"
          :key="item.slotId"
          :code="item.code"
          :size="cardSize"
          :deal-index="item.slotId"
          :highlight="outcome === 'win'"
          :dimmed="isFolded"
          :emphasized="Boolean(!isFolded && showdownSorted && item.code && analyzedSeatHand.keyCards.has(item.code))"
        />
      </TransitionGroup>
      <div
        v-else
        class="relative my-2.5 flex items-center justify-center"
        :class="cardSize === 'md' ? 'h-20 gap-1.5 sm:gap-2' : 'h-14 gap-1'"
      >
        <span
          v-for="i in 5"
          :key="i"
          class="rounded-md border border-dashed border-emerald-300/20 bg-black/15 flex items-center justify-center text-emerald-300/15 font-serif"
          :class="cardSize === 'md' ? 'w-14 h-20 text-base' : 'w-10 h-14 text-xs'"
        >
          ♦
        </span>
        <span class="absolute text-[11px] text-emerald-100/65 font-medium bg-black/35 px-2.5 py-0.5 rounded-full backdrop-blur-sm">
          {{ seat.leave_after_round ? '本局后离座' : '等待发牌' }}
        </span>
      </div>

      <!-- Wager / Profit footer -->
      <div class="relative flex items-center justify-between gap-2 text-[11px] pt-2 border-t border-white/5 min-h-[34px]">
        <div class="flex items-center gap-3">
          <ChipStack v-if="seat.ante > 0" :amount="seat.ante" tone="ante" label="底注" />
          <ChipStack v-if="seat.bet > 0" :amount="seat.bet" tone="bet" label="加注" />
          <span v-if="seat.ante === 0 && seat.bet === 0" class="text-slate-500">暂无下注</span>
        </div>
        <div class="flex items-center gap-2">
          <span
            v-if="phase === 'SHOWDOWN' && settlementInfo"
            :key="`profit-${settlementInfo.net_profit}`"
            class="font-mono font-black text-sm animate-float-up px-2 py-0.5 rounded-lg"
            :class="
              settlementInfo.net_profit > 0
                ? 'text-emerald-300 bg-emerald-500/15 [text-shadow:0_0_10px_rgba(52,211,153,0.7)]'
                : settlementInfo.net_profit < 0
                  ? 'text-rose-300 bg-rose-500/10'
                  : 'text-sky-300 bg-sky-500/10'
            "
          >
            {{ settlementInfo.net_profit > 0 ? '+' : '' }}{{ settlementInfo.net_profit.toLocaleString() }}
          </span>
          <button
            v-if="seat.is_bot && canSit && isBotImmediateLeave"
            :disabled="isActionPending"
            class="btn btn-gold px-2 py-0.5 rounded-md font-extrabold disabled:opacity-50 disabled:cursor-not-allowed"
            title="真人优先：直接顶替此 AI 牌手入座"
            @click="$emit('sitPlayer', seatNo)"
          >
            {{ pendingAction === 'sit_player' ? '顶替中…' : '👑 顶替入座' }}
          </button>
          <button
            v-if="seat.is_bot"
            :disabled="seat.leave_after_round || isActionPending"
            class="btn btn-danger-ghost px-2 py-0.5 rounded-md disabled:opacity-50 disabled:cursor-not-allowed"
            @click="$emit('removeBotPlayer', seatNo)"
          >
            {{
              pendingAction === 'remove_bot_player'
                ? '处理中…'
                : seat.leave_after_round
                  ? '已预约离座'
                  : isBotImmediateLeave
                    ? '移除 AI'
                    : '本局后移除'
            }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
