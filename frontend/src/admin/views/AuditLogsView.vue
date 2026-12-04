<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchAdminAuditLogsApi } from '../api/adminClient'
import PaginationBar from '../components/PaginationBar.vue'
import { useAdminToast } from '../composables/useAdminToast'
import type { AdminAuditLogItem } from '../types/admin'
import {
  AUDIT_TARGET_TYPES,
  extractApiError,
  formatDateTime,
  toIsoOrUndefined,
} from '../utils/format'

const toast = useAdminToast()

// Filters
const adminUsernameInput = ref('')
const actionInput = ref('')
const targetTypeFilter = ref('')
const startTimeInput = ref('')
const endTimeInput = ref('')
const limit = ref(50)
const offset = ref(0)

// List state
const logs = ref<AdminAuditLogItem[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')

// Expanded JSON detail rows
const expandedIds = ref<Set<number>>(new Set())

const commonActions = [
  'admin_login',
  'admin_logout',
  'admin_change_password',
  'user_ban',
  'user_unban',
  'user_reset_password',
  'user_adjust_chips',
  'room_create',
  'room_update',
  'room_force_close',
  'room_reopen',
  'table_inspect',
  'table_view_live_cards',
  'table_abort_round',
  'table_kick_user',
]

async function loadAuditLogs() {
  loading.value = true
  listError.value = ''
  try {
    const res = await fetchAdminAuditLogsApi({
      admin_username: adminUsernameInput.value.trim() || undefined,
      action: actionInput.value.trim() || undefined,
      target_type: targetTypeFilter.value || undefined,
      start_time: toIsoOrUndefined(startTimeInput.value),
      end_time: toIsoOrUndefined(endTimeInput.value),
      limit: limit.value,
      offset: offset.value,
    })
    logs.value = res.items
    total.value = res.total
  } catch (err) {
    listError.value = extractApiError(err, '加载审计日志失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  offset.value = 0
  expandedIds.value = new Set()
  void loadAuditLogs()
}

function handleReset() {
  adminUsernameInput.value = ''
  actionInput.value = ''
  targetTypeFilter.value = ''
  startTimeInput.value = ''
  endTimeInput.value = ''
  offset.value = 0
  expandedIds.value = new Set()
  void loadAuditLogs()
}

function toggleExpand(id: number) {
  const next = new Set(expandedIds.value)
  if (next.has(id)) {
    next.delete(id)
  } else {
    next.add(id)
  }
  expandedIds.value = next
}

function formatJson(detail: Record<string, unknown> | null): string {
  if (!detail) return '{}'
  try {
    return JSON.stringify(detail, null, 2)
  } catch {
    return String(detail)
  }
}

function actionBadgeClass(action: string): string {
  const a = action.toLowerCase()
  if (a.includes('ban') || a.includes('close') || a.includes('abort') || a.includes('kick')) {
    return 'border-rose-500/40 bg-rose-500/15 text-rose-300'
  }
  if (a.includes('adjust') || a.includes('chip') || a.includes('password')) {
    return 'border-amber-500/40 bg-amber-500/15 text-amber-300'
  }
  if (a.includes('login') || a.includes('logout')) {
    return 'border-sky-500/40 bg-sky-500/15 text-sky-300'
  }
  return 'border-slate-700 bg-slate-800 text-slate-200'
}

async function copyJson(detail: Record<string, unknown> | null) {
  try {
    await navigator.clipboard.writeText(formatJson(detail))
    toast.success('已复制审计详情 JSON')
  } catch {
    toast.warning('浏览器不支持自动复制，请手动选择复制')
  }
}

onMounted(() => {
  void loadAuditLogs()
})
</script>

<template>
  <div class="space-y-5">
    <!-- Filter bar -->
    <div class="admin-card p-4">
      <form class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6" @submit.prevent="handleSearch">
        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">操作人账号</label>
          <input
            v-model="adminUsernameInput"
            type="text"
            class="admin-input w-full"
            placeholder="管理员用户名"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">操作动作</label>
          <input
            v-model="actionInput"
            type="text"
            list="audit-action-suggestions"
            class="admin-input w-full font-mono text-xs"
            placeholder="如 user_ban / adjust_chips"
          />
          <datalist id="audit-action-suggestions">
            <option v-for="act in commonActions" :key="act" :value="act" />
          </datalist>
        </div>

        <div>
          <label class="mb-1 block text-xs font-semibold text-slate-400">目标类型</label>
          <select v-model="targetTypeFilter" class="admin-select w-full">
            <option v-for="opt in AUDIT_TARGET_TYPES" :key="opt.value" :value="opt.value">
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

    <!-- Audit Logs Table -->
    <div class="admin-card overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full min-w-[960px] text-left text-sm">
          <thead class="border-b border-slate-800 bg-slate-950/60 text-xs uppercase text-slate-400">
            <tr>
              <th class="px-4 py-3 font-semibold">ID</th>
              <th class="px-4 py-3 font-semibold">操作时间</th>
              <th class="px-4 py-3 font-semibold">操作人</th>
              <th class="px-4 py-3 font-semibold">动作</th>
              <th class="px-4 py-3 font-semibold">目标对象</th>
              <th class="px-4 py-3 font-semibold">来源 IP</th>
              <th class="px-4 py-3 text-right font-semibold">详情 JSON</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/80">
            <tr v-if="loading && logs.length === 0">
              <td colspan="7" class="px-4 py-10 text-center text-slate-400">正在加载操作审计日志...</td>
            </tr>
            <tr v-else-if="logs.length === 0">
              <td colspan="7" class="px-4 py-10 text-center text-slate-500">暂无符合条件的审计日志</td>
            </tr>
            <template v-for="item in logs" :key="item.id">
              <tr
                class="cursor-pointer transition hover:bg-slate-800/40"
                :class="expandedIds.has(item.id) ? 'bg-slate-800/35' : ''"
                @click="toggleExpand(item.id)"
              >
                <td class="px-4 py-3 font-mono text-xs text-slate-400">#{{ item.id }}</td>
                <td class="px-4 py-3 font-mono text-xs text-slate-300">
                  {{ formatDateTime(item.created_at) }}
                </td>
                <td class="px-4 py-3 text-xs">
                  <span class="font-semibold text-slate-100">{{ item.admin_username }}</span>
                  <span v-if="item.admin_id" class="ml-1 font-mono text-slate-500">
                    (#{{ item.admin_id }})
                  </span>
                </td>
                <td class="px-4 py-3">
                  <span
                    class="inline-flex rounded-md border px-2 py-0.5 font-mono text-xs font-medium"
                    :class="actionBadgeClass(item.action)"
                  >
                    {{ item.action }}
                  </span>
                </td>
                <td class="px-4 py-3 font-mono text-xs text-slate-200">
                  <span class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">{{ item.target_type }}</span>
                  <span v-if="item.target_id" class="ml-1.5 text-amber-300">#{{ item.target_id }}</span>
                </td>
                <td class="px-4 py-3 font-mono text-xs text-slate-400">{{ item.ip_address }}</td>
                <td class="px-4 py-3 text-right">
                  <button
                    type="button"
                    class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
                    @click.stop="toggleExpand(item.id)"
                  >
                    {{ expandedIds.has(item.id) ? '收起 ▲' : '查看 JSON ▼' }}
                  </button>
                </td>
              </tr>

              <tr v-if="expandedIds.has(item.id)" class="bg-slate-950/90">
                <td colspan="7" class="px-5 py-4">
                  <div class="rounded-lg border border-slate-800 bg-slate-900/90 p-3.5">
                    <div class="mb-2 flex items-center justify-between">
                      <span class="text-xs font-semibold text-slate-400">
                        审计记录 #{{ item.id }} 详情载荷 (JSON)
                      </span>
                      <button
                        type="button"
                        class="admin-btn-ghost !text-amber-300"
                        @click="copyJson(item.detail)"
                      >
                        复制 JSON
                      </button>
                    </div>
                    <pre
                      class="max-h-80 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-emerald-300"
                    >{{ formatJson(item.detail) }}</pre>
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
        :page-sizes="[20, 50, 100]"
        @update:offset="(val) => { offset = val; loadAuditLogs() }"
        @update:limit="(val) => { limit = val; offset = 0; loadAuditLogs() }"
      />
    </div>
  </div>
</template>
