<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    amount: number
    tone?: 'ante' | 'bet'
    label?: string
  }>(),
  { tone: 'ante', label: '' }
)

// Show 1~5 stacked chips depending on amount magnitude
const chipCount = computed(() => {
  if (props.amount <= 0) return 0
  return Math.min(5, Math.max(1, Math.ceil(Math.log10(props.amount + 1) * 1.6)))
})

const colorClass = computed(() => (props.tone === 'bet' ? ['chip-c5', 'chip-c0', 'chip-c5', 'chip-c0', 'chip-c5'] : ['chip-c1', 'chip-c2', 'chip-c1', 'chip-c2', 'chip-c1']))
</script>

<template>
  <div v-if="amount > 0" class="flex items-center gap-1.5" :title="label">
    <div class="relative w-6" :style="{ height: `${18 + (chipCount - 1) * 4}px` }">
      <span
        v-for="i in chipCount"
        :key="`${amount}-${i}`"
        class="casino-chip absolute left-0 w-6 h-6 animate-chip-drop"
        :class="colorClass[i - 1]"
        :style="{ bottom: `${(i - 1) * 4}px`, animationDelay: `${(i - 1) * 70}ms`, zIndex: i }"
      />
    </div>
    <div class="flex flex-col leading-tight">
      <span v-if="label" class="text-[9px] uppercase tracking-wider text-slate-400">{{ label }}</span>
      <span class="font-mono font-extrabold text-[11px]" :class="tone === 'bet' ? 'text-amber-300' : 'text-slate-100'">
        {{ amount.toLocaleString() }}
      </span>
    </div>
  </div>
</template>
