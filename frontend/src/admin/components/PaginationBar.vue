<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    total: number
    limit: number
    offset: number
    pageSizes?: number[]
  }>(),
  {
    pageSizes: () => [20, 50, 100],
  }
)

const emit = defineEmits<{
  (e: 'update:offset', value: number): void
  (e: 'update:limit', value: number): void
}>()

const currentPage = computed(() => Math.floor(props.offset / props.limit) + 1)
const totalPages = computed(() => Math.max(1, Math.ceil(props.total / props.limit)))
const rangeStart = computed(() => (props.total === 0 ? 0 : props.offset + 1))
const rangeEnd = computed(() => Math.min(props.total, props.offset + props.limit))

function goPage(page: number) {
  const clamped = Math.max(1, Math.min(totalPages.value, page))
  emit('update:offset', (clamped - 1) * props.limit)
}

function onLimitChange(event: Event) {
  const next = Number((event.target as HTMLSelectElement).value)
  if (Number.isFinite(next) && next > 0) {
    emit('update:limit', next)
    emit('update:offset', 0)
  }
}
</script>

<template>
  <div
    class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 px-4 py-3 text-xs text-slate-400"
  >
    <div>
      显示 <span class="font-mono text-slate-200">{{ rangeStart }} - {{ rangeEnd }}</span>，共
      <span class="font-mono font-semibold text-slate-100">{{ total.toLocaleString('zh-CN') }}</span> 条记录
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <label class="flex items-center gap-1.5">
        <span>每页</span>
        <select
          :value="limit"
          class="admin-select !py-1 !px-2 !text-xs"
          @change="onLimitChange"
        >
          <option v-for="size in pageSizes" :key="size" :value="size">{{ size }}</option>
        </select>
      </label>

      <div class="flex items-center gap-1">
        <button
          type="button"
          class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
          :disabled="currentPage <= 1"
          @click="goPage(1)"
        >
          首页
        </button>
        <button
          type="button"
          class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
          :disabled="currentPage <= 1"
          @click="goPage(currentPage - 1)"
        >
          上一页
        </button>
        <span class="px-2 font-mono text-slate-200">{{ currentPage }} / {{ totalPages }}</span>
        <button
          type="button"
          class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
          :disabled="currentPage >= totalPages"
          @click="goPage(currentPage + 1)"
        >
          下一页
        </button>
        <button
          type="button"
          class="admin-btn-secondary !px-2.5 !py-1 !text-xs"
          :disabled="currentPage >= totalPages"
          @click="goPage(totalPages)"
        >
          末页
        </button>
      </div>
    </div>
  </div>
</template>
