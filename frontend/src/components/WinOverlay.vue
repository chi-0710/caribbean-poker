<script setup lang="ts">
import { computed } from 'vue'
import type { RoundResultBanner } from '../types/game'

const props = withDefaults(
  defineProps<{
    result: RoundResultBanner | null
    countdownSeconds?: number
  }>(),
  { countdownSeconds: 0 }
)

defineEmits<{ close: [] }>()

function rand(i: number, salt: number) {
  const x = Math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453
  return x - Math.floor(x)
}

/** Lightweight celebratory particles bursting sideways so they never block dealer cards above. */
const particles = computed(() => {
  if (!props.result || props.result.kind !== 'win') return []
  const count = props.result.tier === 'mega' ? 30 : props.result.tier === 'medium' ? 22 : 16
  return Array.from({ length: count }, (_, i) => {
    const side = i % 2 === 0 ? -1 : 1
    const spreadX = side * (110 + rand(i, 1) * (props.result?.tier === 'mega' ? 230 : 170))
    const spreadY = (rand(i, 2) - 0.5) * (props.result?.tier === 'mega' ? 130 : 90)
    const isCoin = i % 3 !== 0
    return {
      id: i,
      isCoin,
      style: {
        '--tx': `${spreadX.toFixed(1)}px`,
        '--ty': `${spreadY.toFixed(1)}px`,
        '--rot': `${((rand(i, 3) - 0.5) * 540).toFixed(0)}deg`,
        '--delay': `${(rand(i, 4) * 0.28).toFixed(2)}s`,
        '--dur': `${(1.0 + rand(i, 5) * 0.7).toFixed(2)}s`,
        fontSize: `${12 + rand(i, 6) * 10}px`,
        color: isCoin ? undefined : ['#f472b6', '#38bdf8', '#a3e635', '#facc15'][i % 4],
      },
    }
  })
})

const theme = computed(() => {
  const kind = props.result?.kind
  const tier = props.result?.tier
  if (kind === 'win') {
    if (tier === 'mega') {
      return {
        icon: '👑',
        tag: 'MEGA WIN',
        card: 'bg-gradient-to-r from-amber-950/95 via-emerald-950/95 to-amber-900/95 border-amber-300 shadow-[0_14px_46px_rgba(0,0,0,0.75),0_0_42px_rgba(251,191,36,0.45)] ring-1 ring-amber-200/60',
        tagCls: 'bg-amber-300/25 text-amber-100 border-amber-300/70',
        titleCls: 'text-gold-gradient',
        amountCls: 'text-amber-200 [text-shadow:0_0_20px_rgba(251,191,36,0.8)]',
      }
    }
    return {
      icon: '🏆',
      tag: tier === 'medium' ? 'BIG WIN' : 'YOU WIN',
      card: 'bg-gradient-to-r from-emerald-950/95 via-slate-900/95 to-amber-950/90 border-amber-400/75 shadow-[0_12px_36px_rgba(0,0,0,0.65),0_0_28px_rgba(251,191,36,0.22)]',
      tagCls: 'bg-amber-400/20 text-amber-200 border-amber-400/40',
      titleCls: 'text-gold-gradient',
      amountCls: 'text-emerald-300 [text-shadow:0_0_16px_rgba(52,211,153,0.65)]',
    }
  }
  if (kind === 'not_qualified_win') {
    return {
      icon: '⚖️',
      tag: '仅赔底注',
      card: 'bg-gradient-to-r from-amber-950/90 via-slate-900/95 to-amber-950/85 border-amber-400/60 shadow-[0_12px_32px_rgba(0,0,0,0.6)]',
      tagCls: 'bg-amber-500/20 text-amber-200 border-amber-400/45',
      titleCls: 'text-amber-200',
      amountCls: 'text-amber-200',
    }
  }
  if (kind === 'fold') {
    return {
      icon: '✋',
      tag: 'FOLDED',
      card: 'bg-gradient-to-r from-slate-900/95 via-slate-800/90 to-slate-900/95 border-slate-400/50 shadow-[0_12px_32px_rgba(0,0,0,0.55)]',
      tagCls: 'bg-slate-500/20 text-slate-200 border-slate-400/40',
      titleCls: 'text-slate-200',
      amountCls: 'text-slate-300',
    }
  }
  if (kind === 'push') {
    return {
      icon: '🤝',
      tag: 'PUSH',
      card: 'bg-gradient-to-r from-slate-900/95 via-sky-950/90 to-slate-900/95 border-sky-400/60 shadow-[0_12px_32px_rgba(0,0,0,0.6)]',
      tagCls: 'bg-sky-400/20 text-sky-200 border-sky-400/40',
      titleCls: 'text-sky-200',
      amountCls: 'text-sky-200',
    }
  }
  return {
    icon: '🎴',
    tag: 'ROUND OVER',
    card: 'bg-gradient-to-r from-slate-950/95 via-rose-950/85 to-slate-950/95 border-rose-400/55 shadow-[0_12px_32px_rgba(0,0,0,0.6)]',
    tagCls: 'bg-rose-500/20 text-rose-200 border-rose-400/40',
    titleCls: 'text-rose-200',
    amountCls: 'text-rose-300',
  }
})

const capBadgeText = computed(() => {
  const reason = props.result?.capDetail?.reason
  if (reason === 'both') return '单手+爆仓封顶'
  if (reason === 'hand_limit') return '单手封顶'
  if (reason === 'bankroll') return '爆仓封顶'
  return ''
})

const capPillClass = computed(() => {
  const reason = props.result?.capDetail?.reason
  if (reason === 'hand_limit') {
    return 'bg-amber-500/15 border-amber-400/45 text-amber-100'
  }
  return 'bg-rose-500/15 border-rose-400/50 text-rose-100'
})
</script>

<template>
  <div
    v-if="result"
    class="relative w-full flex justify-center pointer-events-none z-20 overflow-visible"
  >
      <div
        role="status"
        aria-live="polite"
        class="result-banner-card pointer-events-auto relative flex flex-wrap items-center justify-between gap-2.5 sm:gap-4 px-4 sm:px-5 py-2.5 sm:py-3 rounded-2xl border backdrop-blur-md cursor-pointer transition-transform duration-200 hover:scale-[1.01]"
        :class="theme.card"
        title="点击关闭结算提示"
        @click="$emit('close')"
      >
        <!-- Subtle top highlight shimmer -->
        <div
          class="pointer-events-none absolute inset-x-8 top-0 h-px bg-gradient-to-r from-transparent via-amber-200/60 to-transparent"
        />

        <!-- Left: Icon + Title + Subtitle -->
        <div class="flex items-center gap-2.5 sm:gap-3 min-w-0 flex-1">
          <span class="text-xl sm:text-2xl shrink-0 leading-none select-none">{{ theme.icon }}</span>
          <div class="min-w-0">
            <div class="flex items-center gap-2 flex-wrap">
              <span
                class="font-display font-black text-base sm:text-xl leading-tight"
                :class="theme.titleCls"
              >
                {{ result.title }}
              </span>
              <span
                class="px-1.5 py-px rounded-full text-[9px] sm:text-[10px] font-extrabold tracking-[0.2em] border"
                :class="theme.tagCls"
              >
                {{ theme.tag }}
              </span>
            </div>
            <div class="text-[11px] sm:text-xs text-slate-200/90 leading-relaxed break-words mt-0.5">
              {{ result.subtitle }}
            </div>
            <div
              v-if="result.capDetail"
              class="mt-1.5 inline-flex flex-wrap items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[10px] sm:text-[11px] font-mono leading-snug"
              :class="capPillClass"
            >
              <span class="font-sans font-bold">{{ capBadgeText }}</span>
              <span class="opacity-60">·</span>
              <span>
                原应净赢
                <strong class="text-white">+{{ result.capDetail.expected.toLocaleString() }}</strong>
                → 实得
                <strong class="text-amber-200">+{{ result.capDetail.actual.toLocaleString() }}</strong>
              </span>
              <template
                v-if="
                  result.capDetail.dealerPool !== undefined &&
                  (result.capDetail.reason === 'bankroll' || result.capDetail.reason === 'both')
                "
              >
                <span class="opacity-60">·</span>
                <span class="text-rose-200/95">
                  可赔总池 {{ result.capDetail.dealerPool.toLocaleString() }}
                </span>
              </template>
            </div>
          </div>
        </div>

        <!-- Right: Net profit + optional next-round countdown + dismiss -->
        <div class="flex items-center gap-2.5 shrink-0 ml-auto">
          <div
            class="font-mono font-black text-xl sm:text-2xl leading-none animate-pop-in"
            :class="theme.amountCls"
          >
            {{ result.amount > 0 ? '+' : '' }}{{ result.amount.toLocaleString() }}
          </div>
          <span
            v-if="countdownSeconds > 0"
            class="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full bg-black/35 border border-white/10 text-[10px] font-mono text-slate-300"
          >
            下局 {{ countdownSeconds }}s
          </span>
          <button
            type="button"
            class="w-6 h-6 rounded-full flex items-center justify-center text-xs text-slate-400 hover:text-white hover:bg-white/10 transition-colors"
            aria-label="关闭结算提示"
            @click.stop="$emit('close')"
          >
            ✕
          </button>
        </div>
      </div>

      <!-- Non-blocking celebratory particles -->
      <span
        v-for="p in particles"
        :key="p.id"
        class="coin-particle select-none pointer-events-none"
        :style="p.style"
      >
        <span v-if="p.isCoin" class="casino-chip chip-c5 inline-block w-5 h-5" />
        <span v-else class="font-black">◆</span>
      </span>
  </div>
</template>
