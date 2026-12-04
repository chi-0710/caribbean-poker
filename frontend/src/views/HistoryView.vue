<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  fetchCareerStatsApi,
  fetchChipLogsPagedApi,
  fetchRoundHistoryPagedApi,
} from '../api/client'
import AnimatedNumber from '../components/AnimatedNumber.vue'
import CareerTrendChart from '../components/CareerTrendChart.vue'
import FloatingSuits from '../components/FloatingSuits.vue'
import PlayingCard from '../components/PlayingCard.vue'
import { useAuthStore } from '../stores/auth'
import type { CareerStats, ChipLogItem, RoundHistoryItem } from '../types/game'

const router = useRouter()
const auth = useAuthStore()

const activeTab = ref<'rounds' | 'chips'>('rounds')
const stats = ref<CareerStats | null>(null)
const trendLimit = ref(50)

// Paginated rounds state
const rounds = ref<RoundHistoryItem[]>([])
const roundsTotal = ref(0)
const roundsPage = ref(1)
const roundsPageSize = 10
const roleFilter = ref<'all' | 'dealer' | 'player'>('all')
const resultFilter = ref<'all' | 'win' | 'lose' | 'push' | 'fold'>('all')

// Paginated chip logs state
const chipLogs = ref<ChipLogItem[]>([])
const chipsTotal = ref(0)
const chipsPage = ref(1)
const chipsPageSize = 20
const bizTypeFilter = ref('')

const loading = ref(false)
const listLoading = ref(false)
const loadError = ref('')

const roundsTotalPages = computed(() => Math.max(1, Math.ceil(roundsTotal.value / roundsPageSize)))
const chipsTotalPages = computed(() => Math.max(1, Math.ceil(chipsTotal.value / chipsPageSize)))

const topHandRanks = computed(() => {
  const counts = stats.value?.hand_rank_counts
  if (!counts) return []
  return Object.entries(counts)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6)
})

async function loadStats() {
  stats.value = await fetchCareerStatsApi(trendLimit.value)
}

async function loadRoundsPage(page = roundsPage.value) {
  listLoading.value = true
  try {
    const res = await fetchRoundHistoryPagedApi({
      limit: roundsPageSize,
      offset: (page - 1) * roundsPageSize,
      role: roleFilter.value,
      result: resultFilter.value,
    })
    rounds.value = res.items
    roundsTotal.value = res.total
    roundsPage.value = page
  } finally {
    listLoading.value = false
  }
}

async function loadChipsPage(page = chipsPage.value) {
  listLoading.value = true
  try {
    const res = await fetchChipLogsPagedApi({
      limit: chipsPageSize,
      offset: (page - 1) * chipsPageSize,
      biz_type: bizTypeFilter.value || undefined,
    })
    chipLogs.value = res.items
    chipsTotal.value = res.total
    chipsPage.value = page
  } finally {
    listLoading.value = false
  }
}

async function loadAllData() {
  loading.value = true
  loadError.value = ''
  try {
    await auth.refreshMe()
    await Promise.all([loadStats(), loadRoundsPage(roundsPage.value), loadChipsPage(chipsPage.value)])
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    loadError.value = typeof detail === 'string' ? detail : '加载历史记录失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

async function handleTrendLimitChange(limit: number) {
  trendLimit.value = limit
  try {
    await loadStats()
  } catch {
    // Keep existing chart
  }
}

async function applyRoundFilters() {
  await loadRoundsPage(1)
}

async function applyChipFilter() {
  await loadChipsPage(1)
}

function formatTime(iso: string | null) {
  if (!iso) return '-'
  return new Date(iso).toLocaleString('zh-CN')
}

function bizTypeBadge(bizType: string) {
  const key = bizType.toLowerCase()
  if (key.includes('guest')) {
    return { label: '游客初始', cls: 'bg-cyan-500/15 text-cyan-200 border-cyan-400/40' }
  }
  if (key.includes('register') || key.includes('bonus') || key.includes('init')) {
    return { label: '初始赠送', cls: 'bg-amber-500/15 text-amber-300 border-amber-400/35' }
  }
  if (key.includes('ante')) {
    return { label: '底注扣除', cls: 'bg-sky-500/15 text-sky-300 border-sky-400/35' }
  }
  if (key.includes('call') || key.includes('bet')) {
    return { label: '加注扣除', cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-400/35' }
  }
  if (key.includes('settle') || key.includes('win') || key.includes('payout')) {
    return { label: '牌局结算', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-400/35' }
  }
  if (key.includes('relief')) {
    return { label: '破产救济', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/50' }
  }
  if (key.includes('admin')) {
    return { label: '后台调账', cls: 'bg-purple-500/15 text-purple-200 border-purple-400/40' }
  }
  if (key.includes('refund')) {
    return { label: '退还筹码', cls: 'bg-teal-500/15 text-teal-300 border-teal-400/35' }
  }
  return { label: bizType, cls: 'bg-slate-700/50 text-slate-300 border-slate-600/50' }
}

onMounted(loadAllData)
</script>

<template>
  <div class="relative min-h-screen casino-bg flex flex-col">
    <FloatingSuits :count="10" />

    <header class="sticky top-0 z-20 glass-panel !border-x-0 !border-t-0 px-4 h-16 flex items-center justify-between">
      <div class="max-w-5xl w-full mx-auto flex items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <button
            class="btn btn-ghost px-3 py-1.5 rounded-lg text-xs font-semibold"
            @click="router.push({ name: 'lobby' })"
          >
            ← 返回大厅
          </button>
          <div>
            <h1 class="font-display font-black text-gold-gradient leading-tight">生涯战绩与筹码流水</h1>
            <p class="text-[10px] tracking-[0.25em] text-slate-400 hidden sm:block">CAREER ANALYTICS &amp; LEDGER</p>
          </div>
        </div>
        <div class="flex items-center gap-2 text-sm font-mono font-bold text-amber-300 bg-black/45 px-3.5 py-1.5 rounded-full border border-amber-400/30">
          <span class="text-xs text-slate-400 font-sans font-normal hidden sm:inline">当前余额</span>
          <span>🪙</span>
          <AnimatedNumber :value="auth.user?.chips ?? 0" />
        </div>
      </div>
    </header>

    <main class="relative max-w-5xl w-full mx-auto px-4 py-6 flex-1">
      <!-- True Full-Career Summary Strip -->
      <section class="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4 animate-fade-up">
        <div class="glass-panel rounded-2xl p-4">
          <div class="text-[11px] text-slate-400">生涯总参战</div>
          <div class="text-2xl font-mono font-black text-white mt-1">
            {{ stats?.total_rounds ?? 0 }}
          </div>
          <div class="text-[10px] text-slate-400 mt-1 font-mono">
            庄 {{ stats?.rounds_as_dealer ?? 0 }} · 闲 {{ stats?.rounds_as_player ?? 0 }}
          </div>
        </div>

        <div class="glass-panel rounded-2xl p-4">
          <div class="text-[11px] text-slate-400">生涯胜率 / 最长连胜</div>
          <div class="text-2xl font-mono font-black text-sky-300 mt-1">
            {{ (stats?.win_rate ?? 0).toFixed(1) }}%
          </div>
          <div class="text-[10px] text-slate-400 mt-1 font-mono">
            {{ stats?.wins ?? 0 }}胜 / {{ stats?.losses ?? 0 }}负 / {{ stats?.pushes ?? 0 }}平 · 连胜 {{ stats?.max_win_streak ?? 0 }}
          </div>
        </div>

        <div class="glass-panel rounded-2xl p-4">
          <div class="text-[11px] text-slate-400">生涯累计净盈亏</div>
          <div
            class="text-2xl font-mono font-black mt-1"
            :class="
              (stats?.total_net_profit ?? 0) > 0
                ? 'text-emerald-300'
                : (stats?.total_net_profit ?? 0) < 0
                  ? 'text-rose-300'
                  : 'text-slate-200'
            "
          >
            {{ (stats?.total_net_profit ?? 0) > 0 ? '+' : '' }}{{ (stats?.total_net_profit ?? 0).toLocaleString() }}
          </div>
          <div class="text-[10px] text-slate-400 mt-1 font-mono">
            庄 {{ (stats?.dealer_net_profit ?? 0) >= 0 ? '+' : '' }}{{ (stats?.dealer_net_profit ?? 0).toLocaleString() }}
            · 闲 {{ (stats?.player_net_profit ?? 0) >= 0 ? '+' : '' }}{{ (stats?.player_net_profit ?? 0).toLocaleString() }}
          </div>
        </div>

        <div class="glass-panel rounded-2xl p-4">
          <div class="text-[11px] text-slate-400">最佳单局 / 最高牌型</div>
          <div class="text-2xl font-mono font-black text-amber-300 mt-1">
            +{{ (stats?.best_single_win ?? 0).toLocaleString() }}
          </div>
          <div class="text-[10px] text-amber-200/80 mt-1 truncate">
            最高牌型：{{ stats?.best_hand_rank || '暂无' }}
          </div>
        </div>
      </section>

      <!-- Hand rank distribution pills -->
      <div
        v-if="topHandRanks.length > 0"
        class="flex flex-wrap items-center gap-2 mb-5 text-[11px]"
      >
        <span class="text-slate-400">常用命中牌型：</span>
        <span
          v-for="[rank, count] in topHandRanks"
          :key="rank"
          class="px-2.5 py-0.5 rounded-full bg-black/35 border border-white/10 text-slate-200 font-medium"
        >
          {{ rank }} <strong class="font-mono text-amber-300 ml-1">×{{ count }}</strong>
        </span>
      </div>

      <!-- Career Cumulative P&L Trend Chart -->
      <CareerTrendChart
        :points="stats?.trend_points ?? []"
        :baseline-profit="stats?.trend_baseline_profit ?? 0"
        :trend-limit="trendLimit"
        @change-limit="handleTrendLimitChange"
      />

      <!-- Tab switcher + Filters -->
      <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div class="flex gap-2">
          <button
            class="btn px-4 py-2 rounded-xl text-sm font-bold"
            :class="activeTab === 'rounds' ? 'btn-gold' : 'btn-ghost text-slate-400'"
            @click="activeTab = 'rounds'"
          >
            历史牌局 ({{ roundsTotal }})
          </button>
          <button
            class="btn px-4 py-2 rounded-xl text-sm font-bold"
            :class="activeTab === 'chips' ? 'btn-gold' : 'btn-ghost text-slate-400'"
            @click="activeTab = 'chips'"
          >
            筹码流水 ({{ chipsTotal }})
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <template v-if="activeTab === 'rounds'">
            <select
              v-model="roleFilter"
              aria-label="按身份筛选"
              class="input-field !w-auto px-2.5 py-1.5 text-xs"
              @change="applyRoundFilters"
            >
              <option value="all">全部身份</option>
              <option value="player">仅闲家</option>
              <option value="dealer">仅坐庄</option>
            </select>
            <select
              v-model="resultFilter"
              aria-label="按结果筛选"
              class="input-field !w-auto px-2.5 py-1.5 text-xs"
              @change="applyRoundFilters"
            >
              <option value="all">全部结果</option>
              <option value="win">仅胜局</option>
              <option value="lose">仅负局</option>
              <option value="push">仅平局</option>
              <option value="fold">仅弃牌</option>
            </select>
          </template>
          <template v-else>
            <select
              v-model="bizTypeFilter"
              aria-label="按业务类型筛选"
              class="input-field !w-auto px-2.5 py-1.5 text-xs"
              @change="applyChipFilter"
            >
              <option value="">全部流水类型</option>
              <option value="ROUND_SETTLE">牌局结算</option>
              <option value="ANTE_BET">底注扣除</option>
              <option value="CALL_BET">加注扣除</option>
              <option value="RELIEF_GRANT">破产救济</option>
              <option value="REGISTER_BONUS">初始赠送</option>
              <option value="GUEST_INIT">游客初始</option>
              <option value="REFUND">退还筹码</option>
              <option value="ADMIN_ADJUST">后台调账</option>
            </select>
          </template>
          <button
            class="btn btn-ghost px-3.5 py-1.5 rounded-xl text-xs font-semibold"
            :disabled="loading || listLoading"
            @click="loadAllData"
          >
            <span class="inline-block" :class="loading || listLoading ? 'animate-spin' : ''">↻</span> 刷新
          </button>
        </div>
      </div>

      <div
        v-if="loadError"
        class="mb-4 px-4 py-3 rounded-xl bg-rose-950/60 border border-rose-700/60 text-rose-200 text-xs flex items-center justify-between gap-2"
      >
        <span>⚠️ {{ loadError }}</span>
        <button class="underline font-semibold" @click="loadAllData">重试</button>
      </div>

      <div v-if="loading" class="flex items-center justify-center gap-2 text-slate-400 text-sm py-12">
        <span class="w-4 h-4 rounded-full border-2 border-amber-300 border-t-transparent animate-spin" />
        加载战绩与流水中...
      </div>

      <!-- Paginated Round History -->
      <div v-else-if="activeTab === 'rounds'" class="space-y-4">
        <div
          v-if="rounds.length === 0"
          class="text-slate-400 text-center py-14 glass-panel rounded-3xl flex flex-col items-center gap-2"
        >
          <span class="text-4xl opacity-60">🃏</span>
          <span>当前筛选条件下暂无历史牌局记录</span>
        </div>

        <div
          v-for="(r, ri) in rounds"
          :key="r.id"
          class="glass-panel rounded-3xl p-5 space-y-3 animate-fade-up transition-all hover:border-amber-400/35"
          :style="{ animationDelay: `${Math.min(ri, 8) * 40}ms` }"
        >
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
            <div class="flex items-center gap-2">
              <span class="font-bold text-white">{{ r.room_name }}</span>
              <span class="text-xs text-slate-500 font-mono bg-black/30 px-2 py-0.5 rounded-md">#{{ r.id }}</span>
              <span
                v-if="r.dealer_capped"
                class="text-[11px] px-2 py-0.5 rounded-full bg-rose-600/20 text-rose-300 border border-rose-500/40 font-bold"
              >
                触发封顶
              </span>
            </div>
            <span class="text-xs text-slate-400 font-mono">{{ formatTime(r.settled_at || r.started_at) }}</span>
          </div>

          <!-- Dealer row -->
          <div
            class="flex flex-wrap items-center justify-between gap-3 p-3 rounded-2xl border"
            :class="
              auth.user?.id === r.dealer_user_id
                ? 'bg-amber-500/10 border-amber-400/40'
                : 'bg-slate-950/60 border-white/5'
            "
          >
            <div class="flex items-center gap-2 text-xs">
              <span class="px-2 py-0.5 rounded-md bg-amber-500/20 text-amber-300 border border-amber-400/30 font-bold">👑 庄家</span>
              <span class="font-semibold text-white">{{ r.dealer_nickname }}</span>
              <span class="text-slate-400">
                {{ r.dealer_hand_rank }}（{{ r.dealer_qualified ? '够格' : '不够格' }}）
              </span>
            </div>
            <div class="flex items-center gap-1">
              <PlayingCard v-for="(c, i) in r.dealer_cards" :key="i" :code="c" size="sm" />
            </div>
            <div
              class="font-mono font-black text-sm px-2.5 py-0.5 rounded-lg"
              :class="r.dealer_net_profit >= 0 ? 'text-emerald-300 bg-emerald-500/15' : 'text-rose-300 bg-rose-500/15'"
            >
              {{ r.dealer_net_profit >= 0 ? '+' : '' }}{{ r.dealer_net_profit.toLocaleString() }}
            </div>
          </div>

          <!-- Players rows -->
          <div class="space-y-2">
            <div
              v-for="p in r.players"
              :key="`${r.id}-${p.seat_no}`"
              class="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 rounded-2xl text-xs border"
              :class="
                auth.user?.id === p.user_id
                  ? 'bg-emerald-500/10 border-emerald-400/35'
                  : 'bg-slate-900/50 border-white/5'
              "
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-mono text-slate-400 bg-black/30 px-1.5 py-0.5 rounded">#{{ p.seat_no }}</span>
                <span class="font-semibold text-slate-100">{{ p.nickname }}</span>
                <span
                  v-if="auth.user?.id === p.user_id"
                  class="text-[9px] px-1.5 py-px rounded-full bg-amber-400 text-slate-950 font-black"
                >
                  YOU
                </span>
                <span class="text-slate-300">{{ p.hand_rank || '已盖牌' }} · {{ p.action === 'call' ? '跟注' : '弃牌' }}</span>
                <span class="font-mono text-slate-400">底注 {{ p.ante_amount }} / 加注 {{ p.bet_amount }}</span>
              </div>
              <div class="flex items-center gap-1">
                <template v-if="p.cards.length > 0">
                  <PlayingCard v-for="(c, i) in p.cards" :key="i" :code="c" size="sm" />
                </template>
                <span
                  v-else
                  class="text-[11px] text-slate-500 italic px-2 py-0.5 rounded bg-black/25 border border-white/5"
                >
                  弃牌未亮牌
                </span>
              </div>
              <div
                class="font-mono font-black text-sm px-2.5 py-0.5 rounded-lg"
                :class="
                  p.net_profit > 0
                    ? 'text-emerald-300 bg-emerald-500/15'
                    : p.net_profit < 0
                      ? 'text-rose-300 bg-rose-500/15'
                      : 'text-sky-300 bg-sky-500/15'
                "
              >
                {{ p.net_profit > 0 ? '+' : '' }}{{ p.net_profit.toLocaleString() }}
              </div>
            </div>
          </div>
        </div>

        <!-- Rounds Pagination Controls -->
        <div
          v-if="roundsTotal > roundsPageSize"
          class="flex items-center justify-between pt-2 text-xs text-slate-300"
        >
          <span>共 {{ roundsTotal }} 局 · 第 {{ roundsPage }} / {{ roundsTotalPages }} 页</span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              :disabled="roundsPage <= 1 || listLoading"
              class="btn btn-ghost px-3 py-1.5 rounded-xl text-xs font-semibold disabled:opacity-40"
              @click="loadRoundsPage(roundsPage - 1)"
            >
              ← 上一页
            </button>
            <button
              type="button"
              :disabled="roundsPage >= roundsTotalPages || listLoading"
              class="btn btn-ghost px-3 py-1.5 rounded-xl text-xs font-semibold disabled:opacity-40"
              @click="loadRoundsPage(roundsPage + 1)"
            >
              下一页 →
            </button>
          </div>
        </div>
      </div>

      <!-- Paginated Chip Logs -->
      <div v-else class="space-y-3 animate-fade-up">
        <div class="glass-panel rounded-3xl overflow-hidden">
          <div v-if="chipLogs.length === 0" class="text-slate-400 text-center py-14">暂无筹码流水记录</div>
          <div v-else class="overflow-x-auto thin-scrollbar">
            <table class="w-full text-sm min-w-[600px]">
              <thead>
                <tr class="border-b border-white/10 bg-black/30 text-slate-400 text-left text-xs">
                  <th class="p-3.5">时间</th>
                  <th class="p-3.5">业务类型</th>
                  <th class="p-3.5">说明</th>
                  <th class="p-3.5 text-right">筹码变动</th>
                  <th class="p-3.5 text-right">变动后余额</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="log in chipLogs"
                  :key="log.id"
                  class="border-b border-white/5 text-xs hover:bg-amber-400/5 transition-colors"
                >
                  <td class="p-3.5 text-slate-400 font-mono whitespace-nowrap">{{ formatTime(log.created_at) }}</td>
                  <td class="p-3.5 whitespace-nowrap">
                    <span
                      class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border"
                      :class="bizTypeBadge(log.biz_type).cls"
                    >
                      {{ bizTypeBadge(log.biz_type).label }}
                    </span>
                  </td>
                  <td class="p-3.5 text-slate-200">
                    <div class="flex items-center flex-wrap gap-1.5">
                      <span>{{ log.remark }}</span>
                      <span
                        v-if="log.round_id != null && !log.remark.includes(`#${log.round_id}`)"
                        class="inline-flex items-center px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-400/30 text-[10px] font-mono font-bold text-amber-200"
                      >
                        局 #{{ log.round_id }}
                      </span>
                    </div>
                  </td>
                  <td
                    class="p-3.5 text-right font-mono font-black whitespace-nowrap"
                    :class="log.change_amount >= 0 ? 'text-emerald-400' : 'text-rose-400'"
                  >
                    {{ log.change_amount >= 0 ? '+' : '' }}{{ log.change_amount.toLocaleString() }}
                  </td>
                  <td class="p-3.5 text-right font-mono font-bold text-amber-300 whitespace-nowrap">
                    {{ log.balance_after.toLocaleString() }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Chips Pagination Controls -->
        <div
          v-if="chipsTotal > chipsPageSize"
          class="flex items-center justify-between pt-1 text-xs text-slate-300"
        >
          <span>共 {{ chipsTotal }} 条流水 · 第 {{ chipsPage }} / {{ chipsTotalPages }} 页</span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              :disabled="chipsPage <= 1 || listLoading"
              class="btn btn-ghost px-3 py-1.5 rounded-xl text-xs font-semibold disabled:opacity-40"
              @click="loadChipsPage(chipsPage - 1)"
            >
              ← 上一页
            </button>
            <button
              type="button"
              :disabled="chipsPage >= chipsTotalPages || listLoading"
              class="btn btn-ghost px-3 py-1.5 rounded-xl text-xs font-semibold disabled:opacity-40"
              @click="loadChipsPage(chipsPage + 1)"
            >
              下一页 →
            </button>
          </div>
        </div>
      </div>
    </main>
  </div>
</template>
