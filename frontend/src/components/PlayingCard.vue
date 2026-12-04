<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    code: string | null
    size?: 'sm' | 'md' | 'lg' | 'dealer'
    /** When provided, the card plays a "deal" animation on mount, staggered by index. */
    dealIndex?: number
    /** Golden glow highlight (e.g. winning hand). */
    highlight?: boolean
    /** Dim the card (e.g. folded hand). */
    dimmed?: boolean
    /** Subtle emphasis for key cards in a made hand or dealer's face-up card. */
    emphasized?: boolean
    /** Optional compact top pill badge (e.g. "明牌"). */
    badge?: string
    /** Suspenseful anticipation glow/pulse while holding a face-down card right before reveal. */
    suspense?: boolean
    /** Disable per-index flip transition delay so an external sequencer controls exact flip timing. */
    instantFlip?: boolean
  }>(),
  {
    size: 'md',
    dealIndex: undefined,
    highlight: false,
    dimmed: false,
    emphasized: false,
    badge: undefined,
    suspense: false,
    instantFlip: false,
  }
)

const animated = computed(() => props.dealIndex !== undefined)
const dealt = ref(!animated.value)
let dealTimer: number | null = null

onMounted(() => {
  if (animated.value) {
    dealTimer = window.setTimeout(() => (dealt.value = true), (props.dealIndex ?? 0) * 90 + 480)
  }
})
onBeforeUnmount(() => {
  if (dealTimer) window.clearTimeout(dealTimer)
})

const isFaceUp = computed(() => Boolean(props.code && props.code.length === 2))
const showFace = computed(() => isFaceUp.value && dealt.value)

const rankLabel = computed(() => {
  if (!props.code) return ''
  const r = props.code[0].toUpperCase()
  return r === 'T' ? '10' : r
})
const isCourt = computed(() => ['J', 'Q', 'K'].includes(rankLabel.value))

const suitInfo = computed(() => {
  if (!props.code) return { symbol: '', red: false }
  const s = props.code[1].toUpperCase()
  switch (s) {
    case 'S':
      return { symbol: '♠', red: false }
    case 'H':
      return { symbol: '♥', red: true }
    case 'D':
      return { symbol: '♦', red: true }
    case 'C':
      return { symbol: '♣', red: false }
    default:
      return { symbol: '?', red: false }
  }
})

const sizeClasses = computed(() => {
  if (props.size === 'sm') return 'w-10 h-14 text-xs rounded-md'
  if (props.size === 'lg') return 'player-hand-card-size'
  if (props.size === 'dealer') return 'dealer-card-size'
  return 'w-14 h-20 text-sm rounded-lg'
})

const frontPadClass = computed(() => (props.size === 'dealer' ? 'dealer-card-pad' : 'p-1'))

const courtSizeClass = computed(() => {
  if (props.size === 'dealer') return 'dealer-card-court'
  if (props.size === 'lg') return 'w-8 h-11 sm:w-10 sm:h-14 text-lg sm:text-2xl'
  if (props.size === 'sm') return 'w-5 h-7 text-[11px]'
  return 'w-7 h-10 text-base'
})

const pipSizeClass = computed(() => {
  if (props.size === 'dealer') return 'dealer-card-pip'
  if (props.size === 'lg') return 'text-2xl sm:text-4xl'
  if (props.size === 'sm') return 'text-lg'
  return 'text-2xl'
})

const backMedallionClass = computed(() => {
  if (props.size === 'dealer') return 'dealer-card-back-medallion'
  if (props.size === 'lg') return 'w-7 h-7 sm:w-9 sm:h-9 text-base sm:text-xl'
  if (props.size === 'sm') return 'w-4 h-4 text-[9px]'
  return 'w-6 h-6 text-sm'
})

const wrapperStyle = computed(() =>
  animated.value ? { animationDelay: `${(props.dealIndex ?? 0) * 90}ms` } : undefined
)
const flipStyle = computed(() =>
  animated.value && !props.instantFlip
    ? { transitionDelay: `${(props.dealIndex ?? 0) * 130}ms` }
    : undefined
)
</script>

<template>
  <div class="relative shrink-0 select-none" :class="[sizeClasses, animated ? 'card-deal' : '']" :style="wrapperStyle">
    <!-- Optional top badge (e.g. dealer upcard indicator) -->
    <span
      v-if="badge && showFace"
      class="pointer-events-none absolute -top-2.5 left-1/2 -translate-x-1/2 z-20 px-1.5 py-px rounded-full bg-gradient-to-r from-amber-200 via-amber-400 to-amber-500 text-slate-950 text-[9px] sm:text-[10px] font-black tracking-wider shadow-md shadow-amber-500/40 whitespace-nowrap"
    >
      {{ badge }}
    </span>

    <div
      class="perspective-1000 w-full h-full transition-[transform,filter,opacity] duration-300"
      :class="[
        highlight ? 'card-winner -translate-y-1' : '',
        emphasized && !highlight && !dimmed ? '-translate-y-1 sm:-translate-y-1.5' : '',
        suspense && !showFace ? 'card-suspense -translate-y-2' : '',
        dimmed ? 'opacity-50 grayscale-[60%]' : '',
        size === 'lg' ? 'hover:-translate-y-2 hover:-rotate-2' : '',
      ]"
    >
      <div
        class="relative w-full h-full preserve-3d transition-transform duration-700 [transition-timing-function:cubic-bezier(0.34,1.4,0.64,1)]"
        :class="showFace ? '' : 'rotate-y-180'"
        :style="flipStyle"
      >
        <!-- Front face -->
        <div
          class="absolute inset-0 backface-hidden overflow-hidden flex flex-col justify-between bg-gradient-to-br from-white via-[#fafaf9] to-slate-200 border border-slate-300/90 shadow-[0_6px_14px_rgba(0,0,0,0.48),inset_0_1px_0_rgba(255,255,255,0.95)]"
          :class="[
            sizeClasses,
            frontPadClass,
            suitInfo.red ? 'text-rose-600' : 'text-slate-900',
            highlight
              ? 'ring-2 ring-amber-400 shadow-[0_0_18px_rgba(251,191,36,0.6)]'
              : emphasized && !dimmed
                ? 'ring-2 ring-amber-300/85 shadow-[0_6px_18px_rgba(251,191,36,0.34)]'
                : '',
          ]"
        >
          <div class="font-extrabold leading-none flex flex-col items-center w-fit">
            <span class="tracking-tighter">{{ rankLabel }}</span>
            <span class="text-[0.8em] -mt-px">{{ suitInfo.symbol }}</span>
          </div>

          <div class="absolute inset-0 flex items-center justify-center pointer-events-none">
            <div
              v-if="isCourt"
              class="flex flex-col items-center justify-center rounded border font-display font-black leading-none"
              :class="[
                suitInfo.red ? 'border-rose-300 bg-rose-50/80' : 'border-slate-300 bg-slate-100/80',
                courtSizeClass,
              ]"
            >
              <span>{{ rankLabel }}</span>
              <span class="text-[0.6em]">{{ suitInfo.symbol }}</span>
            </div>
            <span
              v-else
              class="font-serif leading-none drop-shadow-sm"
              :class="pipSizeClass"
            >
              {{ suitInfo.symbol }}
            </span>
          </div>

          <div class="font-extrabold leading-none self-end rotate-180 flex flex-col items-center w-fit">
            <span class="tracking-tighter">{{ rankLabel }}</span>
            <span class="text-[0.8em] -mt-px">{{ suitInfo.symbol }}</span>
          </div>

          <!-- Gloss -->
          <div class="absolute inset-0 pointer-events-none bg-gradient-to-br from-white/60 via-transparent to-transparent opacity-60" />
        </div>

        <!-- Back face -->
        <div
          class="absolute inset-0 backface-hidden rotate-y-180 overflow-hidden flex items-center justify-center border-2 border-amber-300/80 shadow-[0_4px_10px_rgba(0,0,0,0.5)] bg-[linear-gradient(135deg,#7f1d1d_0%,#450a0a_50%,#7f1d1d_100%)]"
          :class="sizeClasses"
        >
          <div
            class="absolute inset-[3px] rounded-[inherit] border border-amber-200/40 opacity-90 [background-image:linear-gradient(45deg,rgba(251,191,36,0.22)_25%,transparent_25%,transparent_75%,rgba(251,191,36,0.22)_75%),linear-gradient(45deg,rgba(251,191,36,0.22)_25%,transparent_25%,transparent_75%,rgba(251,191,36,0.22)_75%)] [background-size:8px_8px] [background-position:0_0,4px_4px]"
          />
          <div
            class="relative rounded-full bg-gradient-to-br from-amber-200 to-amber-600 text-red-950 flex items-center justify-center font-serif font-black shadow-inner ring-2 ring-red-950/50"
            :class="backMedallionClass"
          >
            ♠
          </div>
          <div class="absolute inset-0 pointer-events-none bg-gradient-to-br from-white/15 via-transparent to-transparent" />
        </div>
      </div>
    </div>
  </div>
</template>
