<script setup lang="ts">
import { computed, ref } from 'vue'
import type { CareerTrendPoint } from '../types/game'

const props = defineProps<{
  points: CareerTrendPoint[]
  baselineProfit: number
  trendLimit: number
}>()

defineEmits<{
  changeLimit: [limit: number]
}>()

const hoveredIdx = ref<number | null>(null)

const chartGeometry = computed(() => {
  if (props.points.length === 0) return null

  const width = 760
  const height = 210
  const padL = 56
  const padR = 18
  const padT = 18
  const padB = 28
  const usableW = width - padL - padR
  const usableH = height - padT - padB

  const series: {
    cumulative: number
    point: CareerTrendPoint | null
    label: string
  }[] = [
    { cumulative: props.baselineProfit, point: null, label: '起点' },
    ...props.points.map((p) => ({
      cumulative: p.cumulative_profit,
      point: p,
      label: `#${p.round_id}`,
    })),
  ]

  const values = series.map((s) => s.cumulative)
  const rawMin = Math.min(...values, 0)
  const rawMax = Math.max(...values, 0)
  const span = Math.max(rawMax - rawMin, 100)
  const minVal = rawMin - span * 0.08
  const maxVal = rawMax + span * 0.08
  const range = Math.max(maxVal - minVal, 1)

  const coords = series.map((s, idx) => {
    const x =
      padL + (series.length === 1 ? usableW / 2 : (idx / (series.length - 1)) * usableW)
    const y = padT + (1 - (s.cumulative - minVal) / range) * usableH
    return { x, y, ...s }
  })

  const zeroY = padT + (1 - (0 - minVal) / range) * usableH
  const polyline = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ')
  const area = `${padL},${zeroY.toFixed(1)} ${polyline} ${coords[coords.length - 1].x.toFixed(1)},${zeroY.toFixed(1)}`
  const latest = coords[coords.length - 1]
  const yTicks = [maxVal, (maxVal + minVal) / 2, minVal].map((val) => ({
    val: Math.round(val),
    y: padT + (1 - (val - minVal) / range) * usableH,
  }))

  return {
    width,
    height,
    padL,
    padR,
    padT,
    padB,
    coords,
    zeroY,
    polyline,
    area,
    latest,
    yTicks,
    positive: latest.cumulative >= 0,
  }
})

const activePoint = computed(() => {
  const geo = chartGeometry.value
  if (!geo) return null
  if (hoveredIdx.value !== null && geo.coords[hoveredIdx.value]) {
    return geo.coords[hoveredIdx.value]
  }
  return geo.latest
})

function formatShortSigned(n: number): string {
  const sign = n > 0 ? '+' : ''
  if (Math.abs(n) >= 1_000_000) return `${sign}${(n / 1_000_000).toFixed(1)}M`
  if (Math.abs(n) >= 10_000) return `${sign}${(n / 1000).toFixed(1)}K`
  return `${sign}${n.toLocaleString()}`
}
</script>

<template>
  <section class="glass-panel rounded-3xl p-4 sm:p-5 mb-6 animate-fade-up">
    <div class="flex flex-wrap items-center justify-between gap-2.5 mb-3">
      <div>
        <h2 class="text-sm sm:text-base font-extrabold text-white flex items-center gap-2">
          <span class="w-1.5 h-4 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          生涯累计盈亏走势图
        </h2>
        <p class="text-[11px] text-slate-400 mt-0.5">
          基于全部已结算牌局的真实累计净盈亏（悬浮或点击数据点查看单局明细）
        </p>
      </div>

      <div class="flex items-center gap-1 bg-black/40 p-1 rounded-xl border border-white/10 text-[11px]">
        <button
          v-for="opt in [20, 50, 100]"
          :key="opt"
          type="button"
          class="px-2.5 py-1 rounded-lg font-semibold transition-colors"
          :class="
            trendLimit === opt
              ? 'bg-amber-400/20 text-amber-200 border border-amber-400/45'
              : 'text-slate-400 hover:text-white'
          "
          @click="$emit('changeLimit', opt)"
        >
          近 {{ opt }} 局
        </button>
      </div>
    </div>

    <div v-if="chartGeometry" class="space-y-3">
      <!-- Active point summary bar -->
      <div
        v-if="activePoint"
        class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-white/10 text-xs"
      >
        <div class="flex flex-wrap items-center gap-2">
          <span class="font-mono font-bold text-amber-200">{{ activePoint.label }}</span>
          <template v-if="activePoint.point">
            <span
              class="px-1.5 py-0.5 rounded text-[10px] font-bold border"
              :class="
                activePoint.point.role === 'dealer'
                  ? 'bg-amber-500/20 text-amber-200 border-amber-400/40'
                  : 'bg-sky-500/15 text-sky-200 border-sky-400/35'
              "
            >
              {{ activePoint.point.role === 'dealer' ? '坐庄' : '闲家' }}
            </span>
            <span class="text-slate-300">{{ activePoint.point.hand_rank || '未亮牌' }}</span>
            <span
              class="font-mono font-bold"
              :class="
                activePoint.point.net_profit > 0
                  ? 'text-emerald-300'
                  : activePoint.point.net_profit < 0
                    ? 'text-rose-300'
                    : 'text-slate-300'
              "
            >
              单局 {{ activePoint.point.net_profit > 0 ? '+' : '' }}{{ activePoint.point.net_profit.toLocaleString() }}
            </span>
          </template>
          <span v-else class="text-slate-400">趋势窗口起始基准</span>
        </div>
        <div class="font-mono font-black">
          <span class="text-slate-400 font-sans font-normal mr-1.5">累计净盈亏</span>
          <span
            :class="
              activePoint.cumulative > 0
                ? 'text-emerald-300'
                : activePoint.cumulative < 0
                  ? 'text-rose-300'
                  : 'text-slate-200'
            "
          >
            {{ activePoint.cumulative > 0 ? '+' : '' }}{{ activePoint.cumulative.toLocaleString() }}
          </span>
        </div>
      </div>

      <!-- SVG chart -->
      <div class="w-full overflow-x-auto thin-scrollbar">
        <svg
          :viewBox="`0 0 ${chartGeometry.width} ${chartGeometry.height}`"
          class="w-full min-w-[460px] h-48 sm:h-52 select-none"
          @mouseleave="hoveredIdx = null"
        >
          <defs>
            <linearGradient id="career-grad-up" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#34d399" stop-opacity="0.34" />
              <stop offset="100%" stop-color="#34d399" stop-opacity="0.01" />
            </linearGradient>
            <linearGradient id="career-grad-down" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#fb7185" stop-opacity="0.32" />
              <stop offset="100%" stop-color="#fb7185" stop-opacity="0.01" />
            </linearGradient>
          </defs>

          <!-- Horizontal grid & Y labels -->
          <g v-for="(tick, ti) in chartGeometry.yTicks" :key="ti">
            <line
              :x1="chartGeometry.padL"
              :y1="tick.y"
              :x2="chartGeometry.width - chartGeometry.padR"
              :y2="tick.y"
              stroke="rgba(148,163,184,0.12)"
              stroke-width="1"
            />
            <text
              :x="chartGeometry.padL - 8"
              :y="tick.y + 3.5"
              text-anchor="end"
              fill="#94a3b8"
              font-size="10"
              font-family="ui-monospace, SFMono-Regular, monospace"
            >
              {{ formatShortSigned(tick.val) }}
            </text>
          </g>

          <!-- Zero axis -->
          <line
            :x1="chartGeometry.padL"
            :y1="chartGeometry.zeroY"
            :x2="chartGeometry.width - chartGeometry.padR"
            :y2="chartGeometry.zeroY"
            stroke="rgba(251,191,36,0.38)"
            stroke-dasharray="4 4"
            stroke-width="1.2"
          />

          <!-- Area + Line -->
          <polygon
            :points="chartGeometry.area"
            :fill="chartGeometry.positive ? 'url(#career-grad-up)' : 'url(#career-grad-down)'"
          />
          <polyline
            fill="none"
            :stroke="chartGeometry.positive ? '#34d399' : '#fb7185'"
            stroke-width="2.4"
            stroke-linecap="round"
            stroke-linejoin="round"
            :points="chartGeometry.polyline"
          />

          <!-- Interactive points -->
          <g v-for="(pt, idx) in chartGeometry.coords" :key="idx">
            <line
              v-if="hoveredIdx === idx"
              :x1="pt.x"
              :y1="chartGeometry.padT"
              :x2="pt.x"
              :y2="chartGeometry.height - chartGeometry.padB"
              stroke="rgba(251,191,36,0.35)"
              stroke-dasharray="3 3"
              stroke-width="1"
            />
            <circle
              :cx="pt.x"
              :cy="pt.y"
              :r="hoveredIdx === idx || idx === chartGeometry.coords.length - 1 ? 4.4 : 2.3"
              :fill="
                hoveredIdx === idx
                  ? '#fde047'
                  : pt.cumulative >= 0
                    ? '#6ee7b7'
                    : '#fda4af'
              "
              stroke="#0f172a"
              stroke-width="1.2"
              class="cursor-pointer transition-all"
              @mouseenter="hoveredIdx = idx"
              @click="hoveredIdx = idx"
            />
            <!-- Invisible wider hit target -->
            <circle
              :cx="pt.x"
              :cy="pt.y"
              r="11"
              fill="transparent"
              class="cursor-pointer"
              @mouseenter="hoveredIdx = idx"
              @click="hoveredIdx = idx"
            />
          </g>
        </svg>
      </div>
    </div>

    <div
      v-else
      class="h-32 rounded-2xl bg-black/25 border border-dashed border-white/10 flex flex-col items-center justify-center text-xs text-slate-400 gap-1.5"
    >
      <span class="text-2xl opacity-60">📈</span>
      <span>完成首局已结算牌局后，将自动绘制您的真实生涯盈亏曲线</span>
    </div>
  </section>
</template>
