<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchAdminRoundDetailApi, fetchAdminRoundsApi } from '../api/adminClient'
import CardBadgeList from '../components/CardBadgeList.vue'
import PaginationBar from '../components/PaginationBar.vue'
import type { AdminRoundDetail, AdminRoundItem } from '../types/admin'
import {
  actionLabel,
  bizTypeBadge,
  extractApiError,
  formatDateTime,
  formatNumber,
  formatSignedNumber,
  resultCodeBadge,
  roundStatusBadge,
  toIsoOrUndefined,
} from '../utils/format'

const route = useRoute()
const router = useRouter()

// Filters
const roomIdInput = ref('')
const userIdInput = ref('')
const statusFilter = ref('')
const startTimeInput = ref('')
const endTimeInput = ref('')
const limit = ref(20)
const offset = ref(0)

// List state
const rounds = ref<AdminRoundItem[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')

// Expanded details cache
const expandedIds = ref<Set<number>>(new Set())
const detailMap = reactive<Record<number, AdminRoundDetail>>({})
const detailLoadingMap = reactive<Record<number, boolean>>({})
const detailErrorMap = reactive<Record<number, string>>({})

async function loadRounds() {
  loading.value = true
  listError.value = ''
  try {
    const parsedRoomId = roomIdInput.value.trim() ? Number(roomIdInput.value.trim()) : undefined
    const parsedUserId = userIdInput.value.trim() ? Number(userIdInput.value.trim()) : undefined

    const res = await fetchAdminRoundsApi({
      room_id: parsedRoomId && Number.isInteger(parsedRoomId) ? parsedRoomId : undefined,
      user_id: parsedUserId && Number.isInteger(parsedUserId) ? parsedUserId : undefined,
      status: statusFilter.value || undefined,
      start_time: toIsoOrUndefined(startTimeInput.value),
      end_time: toIsoOrUndefined(endTimeInput.value),
      limit: limit.value,
      offset: offset.value,
    })
    rounds.value = res.items
    total.value = res.total
  } catch (err) {
    listError.value = extractApiError(err, '加载对局记录失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  offset.value = 0
  expandedIds.value = new Set()
  void loadRounds()
}

function handleReset() {
  roomIdInput.value = ''
  userIdInput.value = ''
  statusFilter.value = ''
  startTimeInput.value = ''
  endTimeInput.value = ''
  offset.value = 0
  expandedIds.value = new Set()
  void router.replace({ name: 'admin-rounds' })
  void loadRounds()
}

async function toggleExpand(roundId: number) {
  const next = new Set(expandedIds.value)
  if (next.has(roundId)) {
    next.delete(roundId)
    expandedIds.value = next
    return
  }
  next.add(roundId)
  expandedIds.value = next

  if (!detailMap[roundId] && !detailLoadingMap[roundId]) {
    detailLoadingMap[roundId] = true
    detailErrorMap[roundId] = ''
    try {
      detailMap[roundId] = await fetchAdminRoundDetailApi(roundId)
    } catch (err) {
      detailErrorMap[roundId] = extractApiError(err, '加载单局明细失败')
    } finally {
      detailLoadingMap[roundId] = false
    }
  }
}

function jumpToRoundChipLogs(roundId: number) {
  void router.push({ name: 'admin-chip-logs', query: { round_id: String(roundId) } })
}

onMounted(() => {
  if (typeof route.query.room_id === 'string' && route.query.room_id) {
    roomIdInput.value = route.query.room_id
  }
  if (typeof route.query.user_id === 'string' && route.query.user_id) {
    userIdInput.value = route.query.user_id
  }
  void loadRounds()
})
</script>

<template>
  <div class="space-y-5">
    <!-- Filter bar -->
    <div class="admin-card p-4">
      <form class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6" @submit.prevent="handleSearch">
        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">房间 ID</label>
          <input
            v-model="roomIdInput"
            type="number"
            min="1"
            class="admin-input w-full font-mono"
            placeholder="例如 1"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">参与用户 ID</label>
          <input
            v-model="userIdInput"
            type="number"
            min="1"
            class="admin-input w-full font-mono"
            placeholder="庄家或闲家 ID"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">对局状态</label>
          <select v-model="statusFilter" class="admin-select w-full">
            <option value="">全部状态</option>
            <option value="settled">已结算 (settled)</option>
            <option value="in_progress">进行中 (in_progress)</option>
            <option value="aborted">已中止 (aborted)</option>
          </select>
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">开始时间（起）</label>
          <input v-model="startTimeInput" type="datetime-local" class="admin-input w-full text-xs" />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">开始时间（止）</label>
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

    <!-- Rounds Table -->
    <div class="admin-card overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full min-w-[1040px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-4 py-3 font-semibold">局号</th>
              <th class="px-4 py-3 font-semibold">房间</th>
              <th class="px-4 py-3 font-semibold">状态</th>
              <th class="px-4 py-3 font-semibold">庄家</th>
              <th class="px-4 py-3 font-semibold">庄家牌型 / 标记</th>
              <th class="px-4 py-3 font-semibold">闲家数</th>
              <th class="px-4 py-3 font-semibold">庄家净盈亏</th>
              <th class="px-4 py-3 font-semibold">开始 / 结算时间</th>
              <th class="px-4 py-3 text-right font-semibold">明细</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && rounds.length === 0">
              <td colspan="9" class="px-4 py-10 text-center text-slate-400">正在加载对局记录...</td>
            </tr>
            <tr v-else-if="rounds.length === 0">
              <td colspan="9" class="px-4 py-10 text-center text-slate-500">暂无符合条件的对局记录</td>
            </tr>
            <template v-for="r in rounds" :key="r.id">
              <tr
                class="cursor-pointer transition hover:bg-slate-800/40"
                :class="expandedIds.has(r.id) ? 'bg-slate-800/35' : ''"
                @click="toggleExpand(r.id)"
              >
                <td class="px-4 py-3 font-mono text-xs font-semibold text-slate-200">#{{ r.id }}</td>
                <td class="px-4 py-3">
                  <div class="font-medium text-slate-100">{{ r.room_name }}</div>
                  <div class="font-mono text-[11px] text-slate-500">Room #{{ r.room_id }}</div>
                </td>
                <td class="px-4 py-3">
                  <span
                    class="inline-flex rounded-md border px-2 py-0.5 text-xs font-medium"
                    :class="roundStatusBadge(r.status).cls"
                  >
                    {{ roundStatusBadge(r.status).label }}
                  </span>
                </td>
                <td class="px-4 py-3 text-xs">
                  <div class="font-medium text-slate-100">{{ r.dealer_nickname }}</div>
                  <div class="font-mono text-slate-400">
                    @{{ r.dealer_username }} (#{{ r.dealer_user_id }})
                  </div>
                </td>
                <td class="px-4 py-3 text-xs">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="font-medium text-slate-200">{{ r.dealer_hand_rank || '-' }}</span>
                    <span
                      v-if="r.status === 'settled' && !r.dealer_qualified"
                      class="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300"
                    >
                      不合格
                    </span>
                    <span
                      v-if="r.dealer_capped"
                      class="rounded border border-rose-500/45 bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300"
                    >
                      💥 爆仓封顶
                    </span>
                  </div>
                </td>
                <td class="px-4 py-3 font-mono text-xs text-slate-200">{{ r.player_count }} 人</td>
                <td
                  class="px-4 py-3 font-mono font-semibold"
                  :class="
                    r.dealer_net_profit > 0
                      ? 'text-emerald-400'
                      : r.dealer_net_profit < 0
                        ? 'text-rose-400'
                        : 'text-slate-300'
                  "
                >
                  {{ formatSignedNumber(r.dealer_net_profit) }}
                </td>
                <td class="px-4 py-3 font-mono text-[11px] text-slate-400">
                  <div>起：{{ formatDateTime(r.started_at) }}</div>
                  <div v-if="r.settled_at">止：{{ formatDateTime(r.settled_at) }}</div>
                </td>
                <td class="px-4 py-3 text-right">
                  <button
                    type="button"
                    class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                    @click.stop="toggleExpand(r.id)"
                  >
                    {{ expandedIds.has(r.id) ? '收起 ▲' : '展开 ▼' }}
                  </button>
                </td>
              </tr>

              <!-- Expanded Round Detail Row -->
              <tr v-if="expandedIds.has(r.id)" class="bg-slate-950/90">
                <td colspan="9" class="px-5 py-4">
                  <div v-if="detailLoadingMap[r.id]" class="py-6 text-center text-xs text-slate-400">
                    正在加载第 #{{ r.id }} 局详细手牌与账本...
                  </div>
                  <div
                    v-else-if="detailErrorMap[r.id]"
                    class="rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
                  >
                    {{ detailErrorMap[r.id] }}
                  </div>
                  <div v-else-if="detailMap[r.id]" class="space-y-4">
                    <!-- Dealer hand summary -->
                    <div class="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-amber-500/25 bg-slate-900/80 p-3.5">
                      <div class="flex flex-wrap items-center gap-3">
                        <span class="rounded bg-amber-500/20 px-2 py-0.5 text-xs font-bold text-amber-300">
                          庄家手牌
                        </span>
                        <CardBadgeList :cards="detailMap[r.id].dealer_cards" empty-text="未发牌" />
                        <span class="text-xs font-semibold text-slate-200">
                          {{ detailMap[r.id].dealer_hand_rank || '-' }}
                        </span>
                        <span
                          class="rounded border px-2 py-0.5 text-[11px]"
                          :class="
                            detailMap[r.id].dealer_qualified
                              ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                              : 'border-amber-500/35 bg-amber-500/10 text-amber-300'
                          "
                        >
                          {{ detailMap[r.id].dealer_qualified ? '庄家合格 (≥AK)' : '庄家不合格' }}
                        </span>
                        <span
                          v-if="detailMap[r.id].dealer_capped"
                          class="rounded border border-rose-500/45 bg-rose-500/20 px-2 py-0.5 text-[11px] font-semibold text-rose-300"
                        >
                          💥 触发庄家爆仓按比例封顶赔付
                        </span>
                      </div>

                      <button
                        type="button"
                        class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                        @click="jumpToRoundChipLogs(r.id)"
                      >
                        在流水页查看本局 ↗
                      </button>
                    </div>

                    <!-- Seat players breakdown -->
                    <div class="overflow-x-auto rounded-lg border border-slate-800">
                      <table class="w-full min-w-[820px] text-left text-xs">
                        <thead class="bg-slate-900 text-[11px] uppercase text-slate-400">
                          <tr>
                            <th class="px-3 py-2">座位</th>
                            <th class="px-3 py-2">闲家</th>
                            <th class="px-3 py-2">手牌</th>
                            <th class="px-3 py-2">牌型</th>
                            <th class="px-3 py-2">操作</th>
                            <th class="px-3 py-2">底注 / 加注</th>
                            <th class="px-3 py-2">理论赔付 / 实际赔付</th>
                            <th class="px-3 py-2">净盈亏</th>
                            <th class="px-3 py-2">结算结果</th>
                          </tr>
                        </thead>
                        <tbody class="divide-y divide-slate-800/70 bg-slate-950/70">
                          <tr v-if="detailMap[r.id].players.length === 0">
                            <td colspan="9" class="px-3 py-4 text-center text-slate-500">
                              本局无已结算闲家记录
                            </td>
                          </tr>
                          <tr v-for="p in detailMap[r.id].players" :key="`${r.id}-${p.seat_no}-${p.user_id}`">
                            <td class="px-3 py-2.5 font-mono text-slate-400">#{{ p.seat_no }}</td>
                            <td class="px-3 py-2.5">
                              <div class="font-medium text-slate-200">{{ p.nickname }}</div>
                              <div class="font-mono text-[10px] text-slate-500">
                                @{{ p.username }} (#{{ p.user_id }})
                              </div>
                            </td>
                            <td class="px-3 py-2.5">
                              <CardBadgeList :cards="p.cards" empty-text="-" />
                            </td>
                            <td class="px-3 py-2.5 text-slate-200">{{ p.hand_rank || '-' }}</td>
                            <td class="px-3 py-2.5 text-sky-300">{{ actionLabel(p.action) }}</td>
                            <td class="px-3 py-2.5 font-mono text-slate-200">
                              {{ formatNumber(p.ante_amount) }} / {{ formatNumber(p.bet_amount) }}
                            </td>
                            <td class="px-3 py-2.5 font-mono text-slate-300">
                              {{ formatNumber(p.expected_profit) }} / {{ formatNumber(p.actual_profit) }}
                            </td>
                            <td
                              class="px-3 py-2.5 font-mono font-bold"
                              :class="
                                p.net_profit > 0
                                  ? 'text-emerald-400'
                                  : p.net_profit < 0
                                    ? 'text-rose-400'
                                    : 'text-slate-300'
                              "
                            >
                              {{ formatSignedNumber(p.net_profit) }}
                            </td>
                            <td class="px-3 py-2.5">
                              <span
                                class="inline-flex rounded border px-1.5 py-0.5 text-[11px]"
                                :class="resultCodeBadge(p.result_code).cls"
                              >
                                {{ resultCodeBadge(p.result_code).label }}
                              </span>
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>

                    <!-- Round chip logs -->
                    <div v-if="detailMap[r.id].chip_logs.length > 0" class="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
                      <div class="mb-2 text-xs font-semibold text-slate-400">
                        关联筹码流水 ({{ detailMap[r.id].chip_logs.length }} 条)
                      </div>
                      <div class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                        <div
                          v-for="cl in detailMap[r.id].chip_logs"
                          :key="cl.id"
                          class="flex items-center justify-between rounded border border-slate-800/80 bg-slate-950/70 px-3 py-1.5 text-xs"
                        >
                          <div class="flex items-center gap-2 min-w-0">
                            <span
                              class="shrink-0 rounded border px-1.5 py-0.5 text-[10px]"
                              :class="bizTypeBadge(cl.biz_type).cls"
                            >
                              {{ bizTypeBadge(cl.biz_type).label }}
                            </span>
                            <span class="truncate text-slate-200">{{ cl.nickname }}</span>
                            <span class="truncate text-slate-500">{{ cl.remark }}</span>
                          </div>
                          <span
                            class="shrink-0 font-mono font-bold ml-2"
                            :class="cl.change_amount >= 0 ? 'text-emerald-400' : 'text-rose-400'"
                          >
                            {{ formatSignedNumber(cl.change_amount) }}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :total="total"
        :limit="limit"
        :offset="offset"
        @update:offset="(val) => { offset = val; loadRounds() }"
        @update:limit="(val) => { limit = val; offset = 0; loadRounds() }"
      />
    </div>
  </div>
</template>
