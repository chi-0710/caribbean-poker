<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  remaining: number
  total: number
}>()

const R = 20
const C = 2 * Math.PI * R

const ratio = computed(() => {
  if (!props.total || props.total <= 0) return 0
  return Math.max(0, Math.min(1, props.remaining / props.total))
})

const urgent = computed(() => props.remaining <= 5)
const color = computed(() => (props.remaining <= 5 ? '#fb7185' : props.remaining <= 10 ? '#fbbf24' : '#34d399'))
</script>

<template>
  <div
    class="relative w-14 h-14 flex items-center justify-center rounded-full bg-slate-950/80 shadow-lg shadow-black/50"
    :class="urgent ? 'animate-pulse' : ''"
  >
    <svg class="absolute inset-0 -rotate-90" viewBox="0 0 48 48">
      <circle cx="24" cy="24" :r="R" fill="none" stroke="rgba(148,163,184,0.18)" stroke-width="4" />
      <circle
        cx="24"
        cy="24"
        :r="R"
        fill="none"
        :stroke="color"
        stroke-width="4"
        stroke-linecap="round"
        :stroke-dasharray="C"
        :stroke-dashoffset="C * (1 - ratio)"
        style="transition: stroke-dashoffset 0.3s linear, stroke 0.3s ease; filter: drop-shadow(0 0 4px currentColor)"
      />
    </svg>
    <Transition name="swap" mode="out-in">
      <span :key="remaining" class="relative font-mono font-extrabold text-base" :style="{ color }">
        {{ remaining }}
      </span>
    </Transition>
  </div>
</template>
