<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchAdminChipLogsApi } from '../api/adminClient'
import PaginationBar from '../components/PaginationBar.vue'
import type { AdminChipLogItem } from '../types/admin'
import {
  BIZ_TYPE_OPTIONS,
  bizTypeBadge,
  extractApiError,
  formatDateTime,
  formatNumber,
  formatSignedNumber,
  toIsoOrUndefined,
} from '../utils/format'

const route = useRoute()
const router = useRouter()

// Filters
const userIdInput = ref('')
const roundIdInput = ref('')
const bizTypeFilter = ref('')
const startTimeInput = ref('')
const endTimeInput = ref('')
const limit = ref(50)
const offset = ref(0)

// List state
const logs = ref<AdminChipLogItem[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')

async function loadChipLogs() {
  loading.value = true
  listError.value = ''
  try {
    const parsedUserId = userIdInput.value.trim() ? Number(userIdInput.value.trim()) : undefined
    const parsedRoundId = roundIdInput.value.trim() ? Number(roundIdInput.value.trim()) : undefined

    const res = await fetchAdminChipLogsApi({
      user_id: parsedUserId && Number.isInteger(parsedUserId) ? parsedUserId : undefined,
      round_id: parsedRoundId && Number.isInteger(parsedRoundId) ? parsedRoundId : undefined,
      biz_type: bizTypeFilter.value || undefined,
      start_time: toIsoOrUndefined(startTimeInput.value),
      end_time: toIsoOrUndefined(endTimeInput.value),
      limit: limit.value,
      offset: offset.value,
    })
    logs.value = res.items
    total.value = res.total
  } catch (err) {
    listError.value = extractApiError(err, '加载筹码流水失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  offset.value = 0
  void loadChipLogs()
}

function handleReset() {
  userIdInput.value = ''
  roundIdInput.value = ''
  bizTypeFilter.value = ''
  startTimeInput.value = ''
  endTimeInput.value = ''
  offset.value = 0
  void router.replace({ name: 'admin-chip-logs' })
  void loadChipLogs()
}

function filterByUser(userId: number) {
  userIdInput.value = String(userId)
  handleSearch()
}

function filterByRound(roundId: number) {
  roundIdInput.value = String(roundId)
  handleSearch()
}

onMounted(() => {
  if (typeof route.query.user_id === 'string' && route.query.user_id) {
    userIdInput.value = route.query.user_id
  }
  if (typeof route.query.round_id === 'string' && route.query.round_id) {
    roundIdInput.value = route.query.round_id
  }
  if (typeof route.query.biz_type === 'string' && route.query.biz_type) {
    bizTypeFilter.value = route.query.biz_type
  }
  void loadChipLogs()
})
</script>

<template>
  <div class="space-y-5">
    <!-- Filter bar -->
    <div class="admin-card p-4">
      <form class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6" @submit.prevent="handleSearch">
        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">用户 ID</label>
          <input
            v-model="userIdInput"
            type="number"
            min="1"
            class="admin-input w-full font-mono"
            placeholder="例如 1"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">对局局号</label>
          <input
            v-model="roundIdInput"
            type="number"
            min="1"
            class="admin-input w-full font-mono"
            placeholder="例如 100"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">业务类型</label>
          <select v-model="bizTypeFilter" class="admin-select w-full">
            <option v-for="opt in BIZ_TYPE_OPTIONS" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">时间（起）</label>
          <input v-model="startTimeInput" type="datetime-local" class="admin-input w-full text-xs" />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">时间（止）</label>
          <input v-model="endTimeInput" type="datetime-local" class="admin-input w-full text-xs" />
        </div>

        <div class="flex items-end gap-2">
          <button type="submit" class="admin-btn-primary flex-1">检索</button>
          <button type="button" class="admin-btn-secondary" @click="handleReset">重置</button>
        </div>
      </form>
    </div>

    <div
      v-if="listError"
      class="rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
    >
      {{ listError }}
    </div>

    <!-- Chip Logs Table -->
    <div class="admin-card overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full min-w-[980px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-4 py-3 font-semibold">流水 ID</th>
              <th class="px-4 py-3 font-semibold">时间</th>
              <th class="px-4 py-3 font-semibold">玩家</th>
              <th class="px-4 py-3 font-semibold">业务类型</th>
              <th class="px-4 py-3 font-semibold">关联局号</th>
              <th class="px-4 py-3 text-right font-semibold">变动额</th>
              <th class="px-4 py-3 text-right font-semibold">变动后余额</th>
              <th class="px-4 py-3 font-semibold">备注</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && logs.length === 0">
              <td colspan="8" class="px-4 py-10 text-center text-slate-400">正在加载筹码流水...</td>
            </tr>
            <tr v-else-if="logs.length === 0">
              <td colspan="8" class="px-4 py-10 text-center text-slate-500">暂无符合条件的筹码流水</td>
            </tr>
            <tr
              v-for="item in logs"
              :key="item.id"
              class="transition hover:bg-slate-800/40"
            >
              <td class="px-4 py-3 font-mono text-xs text-slate-400">#{{ item.id }}</td>
              <td class="px-4 py-3 font-mono text-xs text-slate-400">
                {{ formatDateTime(item.created_at) }}
              </td>
              <td class="px-4 py-3 text-xs">
                <button
                  type="button"
                  class="text-left hover:text-amber-300"
                  title="点击按此用户筛选"
                  @click="filterByUser(item.user_id)"
                >
                  <div class="font-medium text-slate-100">{{ item.nickname }}</div>
                  <div class="font-mono text-slate-400">@{{ item.username }} (#{{ item.user_id }})</div>
                </button>
              </td>
              <td class="px-4 py-3">
                <span
                  class="inline-flex rounded-md border px-2 py-0.5 text-xs font-medium"
                  :class="bizTypeBadge(item.biz_type).cls"
                >
                  {{ bizTypeBadge(item.biz_type).label }}
                </span>
              </td>
              <td class="px-4 py-3 font-mono text-xs">
                <button
                  v-if="item.round_id"
                  type="button"
                  class="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-sky-300 hover:border-sky-500/50"
                  title="点击按此局号筛选"
                  @click="filterByRound(item.round_id)"
                >
                  #{{ item.round_id }}
                </button>
                <span v-else class="text-slate-600">-</span>
              </td>
              <td
                class="px-4 py-3 text-right font-mono font-bold"
                :class="
                  item.change_amount > 0
                    ? 'text-emerald-400'
                    : item.change_amount < 0
                      ? 'text-rose-400'
                      : 'text-slate-300'
                "
              >
                {{ formatSignedNumber(item.change_amount) }}
              </td>
              <td class="px-4 py-3 text-right font-mono text-xs text-amber-200">
                {{ formatNumber(item.balance_after) }}
              </td>
              <td class="px-4 py-3 max-w-[280px] truncate text-xs text-slate-300" :title="item.remark">
                {{ item.remark || '-' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :total="total"
        :limit="limit"
        :offset="offset"
        :page-sizes="[20, 50, 100]"
        @update:offset="(val) => { offset = val; loadChipLogs() }"
        @update:limit="(val) => { limit = val; offset = 0; loadChipLogs() }"
      />
    </div>
  </div>
</template>
