<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { fetchDashboardOverviewApi } from '../api/adminClient'
import type { DashboardOverview } from '../types/admin'
import {
  extractApiError,
  formatDateTime,
  formatNumber,
  formatSignedNumber,
  phaseBadge,
} from '../utils/format'

const router = useRouter()

const overview = ref<DashboardOverview | null>(null)
const loading = ref(false)
const refreshing = ref(false)
const error = ref('')
const autoRefresh = ref(true)
const lastUpdatedAt = ref<string>('')

let pollTimer: number | null = null

async function loadOverview(silent = false) {
  if (silent) {
    refreshing.value = true
  } else {
    loading.value = true
  }
  error.value = ''
  try {
    overview.value = await fetchDashboardOverviewApi()
    lastUpdatedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  } catch (err) {
    error.value = extractApiError(err, '获取监控概览失败')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling() {
  stopPolling()
  if (!autoRefresh.value) return
  pollTimer = window.setInterval(() => {
    if (!document.hidden) {
      void loadOverview(true)
    }
  }, 5000)
}

watch(autoRefresh, (enabled) => {
  if (enabled) {
    startPolling()
  } else {
    stopPolling()
  }
})

onMounted(() => {
  void loadOverview(false)
  startPolling()
})

onBeforeUnmount(() => {
  stopPolling()
})

function openRoomTable(roomId: number) {
  void router.push({ name: 'admin-rooms', query: { table: String(roomId) } })
}
</script>

<template>
  <div class="space-y-6">
    <!-- Top toolbar -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 class="text-lg font-bold text-slate-100">实时运行监控</h2>
        <p class="mt-0.5 text-xs text-slate-400">
          服务器时间：
          <span class="font-mono text-slate-300">{{ formatDateTime(overview?.server_time) }}</span>
          <span v-if="lastUpdatedAt" class="ml-3 text-slate-500">
            最近拉取：{{ lastUpdatedAt }}
          </span>
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2.5">
        <label
          class="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs text-slate-300"
        >
          <input
            v-model="autoRefresh"
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 accent-amber-500"
          />
          <span>每 5 秒自动刷新</span>
          <span
            class="h-2 w-2 rounded-full"
            :class="autoRefresh ? 'animate-pulse bg-emerald-400' : 'bg-slate-600'"
          />
        </label>

        <button
          type="button"
          class="admin-btn-secondary !py-1.5 !text-xs"
          :disabled="loading || refreshing"
          @click="loadOverview(false)"
        >
          {{ refreshing ? '刷新中...' : '立即刷新' }}
        </button>
      </div>
    </div>

    <!-- Error banner -->
    <div
      v-if="error"
      class="rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
    >
      {{ error }}
    </div>

    <!-- KPI Grid -->
    <div class="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
      <!-- Online WS & Users -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            实时在线 (WS / 玩家)
          </span>
          <span class="rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
            实时
          </span>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="font-mono text-3xl font-bold text-slate-100">
            {{ formatNumber(overview?.online_connections) }}
          </span>
          <span class="text-xs text-slate-400">WS 连接</span>
          <span class="mx-1 text-slate-600">/</span>
          <span class="font-mono text-xl font-bold text-emerald-400">
            {{ formatNumber(overview?.online_users_count) }}
          </span>
          <span class="text-xs text-slate-400">在线玩家</span>
        </div>
      </div>

      <!-- Active rooms & Playing tables -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            房间与对局中牌桌
          </span>
          <button
            type="button"
            class="text-xs text-amber-400 hover:text-amber-300"
            @click="router.push({ name: 'admin-rooms' })"
          >
            房间管控 →
          </button>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="font-mono text-3xl font-bold text-slate-100">
            {{ formatNumber(overview?.active_rooms_count) }}
          </span>
          <span class="text-xs text-slate-400">活跃房间</span>
          <span class="mx-1 text-slate-600">/</span>
          <span class="font-mono text-xl font-bold text-amber-400">
            {{ formatNumber(overview?.playing_tables_count) }}
          </span>
          <span class="text-xs text-slate-400">对局中</span>
        </div>
      </div>

      <!-- Total Users / Banned / Today New -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            玩家账号统计
          </span>
          <button
            type="button"
            class="text-xs text-amber-400 hover:text-amber-300"
            @click="router.push({ name: 'admin-users' })"
          >
            用户管理 →
          </button>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="font-mono text-3xl font-bold text-slate-100">
            {{ formatNumber(overview?.total_users) }}
          </span>
          <span class="text-xs text-slate-400">总玩家</span>
        </div>
        <div class="mt-2 flex items-center gap-4 text-xs">
          <span class="text-sky-300">
            今日新增：<strong class="font-mono">{{ formatNumber(overview?.today_new_users) }}</strong>
          </span>
          <span class="text-rose-300">
            已封禁：<strong class="font-mono">{{ formatNumber(overview?.banned_users) }}</strong>
          </span>
        </div>
      </div>

      <!-- Total chips in circulation -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            全站总流通筹码
          </span>
          <button
            type="button"
            class="text-xs text-amber-400 hover:text-amber-300"
            @click="router.push({ name: 'admin-chip-logs' })"
          >
            筹码流水 →
          </button>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="font-mono text-3xl font-bold text-amber-300">
            {{ formatNumber(overview?.total_chips_in_circulation) }}
          </span>
          <span class="text-xs text-slate-400">筹码</span>
        </div>
        <div class="mt-2 text-xs text-slate-500">所有玩家账户当前实时筹码总额</div>
      </div>

      <!-- Today / Total Rounds -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            对局场次统计
          </span>
          <button
            type="button"
            class="text-xs text-amber-400 hover:text-amber-300"
            @click="router.push({ name: 'admin-rounds' })"
          >
            对局记录 →
          </button>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="font-mono text-3xl font-bold text-slate-100">
            {{ formatNumber(overview?.today_rounds_count) }}
          </span>
          <span class="text-xs text-slate-400">今日对局</span>
          <span class="mx-1 text-slate-600">/</span>
          <span class="font-mono text-xl font-semibold text-slate-300">
            {{ formatNumber(overview?.total_rounds_count) }}
          </span>
          <span class="text-xs text-slate-400">累计</span>
        </div>
      </div>

      <!-- Today dealer net profit -->
      <div class="admin-card p-5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold uppercase tracking-wider text-slate-400">
            今日庄家净盈亏汇总
          </span>
          <span class="text-xs text-slate-500">已结算局</span>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span
            class="font-mono text-3xl font-bold"
            :class="
              (overview?.today_dealer_net_profit ?? 0) > 0
                ? 'text-emerald-400'
                : (overview?.today_dealer_net_profit ?? 0) < 0
                  ? 'text-rose-400'
                  : 'text-slate-200'
            "
          >
            {{ formatSignedNumber(overview?.today_dealer_net_profit) }}
          </span>
          <span class="text-xs text-slate-400">筹码</span>
        </div>
        <div class="mt-2 text-xs text-slate-500">正值代表庄家侧总盈利，负值代表闲家侧总盈利</div>
      </div>
    </div>

    <!-- Live Active Tables -->
    <div class="admin-card overflow-hidden">
      <div class="flex items-center justify-between border-b border-slate-800 px-5 py-4">
        <div>
          <h3 class="text-sm font-bold text-slate-100">实时活跃牌桌列表</h3>
          <p class="mt-0.5 text-xs text-slate-400">
            当前内存中运行中的房间牌桌状态（点击可进入实时牌桌管控抽屉）
          </p>
        </div>
        <span class="rounded-full bg-slate-800 px-2.5 py-1 font-mono text-xs text-slate-300">
          共 {{ overview?.live_rooms.length ?? 0 }} 桌
        </span>
      </div>

      <div class="overflow-x-auto">
        <table class="w-full min-w-[760px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-5 py-3 font-semibold">房间 ID</th>
              <th class="px-4 py-3 font-semibold">房间名称</th>
              <th class="px-4 py-3 font-semibold">当前阶段</th>
              <th class="px-4 py-3 font-semibold">庄家</th>
              <th class="px-4 py-3 font-semibold">闲家座位</th>
              <th class="px-4 py-3 font-semibold">在线玩家 / WS</th>
              <th class="px-5 py-3 text-right font-semibold">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && !overview">
              <td colspan="7" class="px-5 py-10 text-center text-sm text-slate-400">
                正在加载实时监控数据...
              </td>
            </tr>
            <tr v-else-if="!overview || overview.live_rooms.length === 0">
              <td colspan="7" class="px-5 py-10 text-center text-sm text-slate-500">
                当前暂无活跃在线牌桌
              </td>
            </tr>
            <tr
              v-for="room in overview?.live_rooms ?? []"
              :key="room.room_id"
              class="transition hover:bg-slate-800/40"
            >
              <td class="px-5 py-3 font-mono text-xs text-slate-400">#{{ room.room_id }}</td>
              <td class="px-4 py-3 font-medium text-slate-100">{{ room.room_name }}</td>
              <td class="px-4 py-3">
                <span
                  class="inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium"
                  :class="phaseBadge(room.phase).cls"
                >
                  {{ phaseBadge(room.phase).label }}
                </span>
              </td>
              <td class="px-4 py-3 text-xs">
                <span v-if="room.has_dealer" class="font-medium text-amber-300">
                  {{ room.dealer_nickname || '已入座' }}
                </span>
                <span v-else class="text-slate-500">空庄</span>
              </td>
              <td class="px-4 py-3 font-mono text-xs text-slate-200">
                {{ room.player_count }} / {{ room.max_players }}
              </td>
              <td class="px-4 py-3 font-mono text-xs">
                <span class="text-emerald-400">{{ room.online_users }}</span>
                <span class="text-slate-500"> 人 / </span>
                <span class="text-slate-300">{{ room.online_connections }}</span>
                <span class="text-slate-500"> 连接</span>
              </td>
              <td class="px-5 py-3 text-right">
                <button
                  type="button"
                  class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                  @click="openRoomTable(room.room_id)"
                >
                  查看牌桌
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
