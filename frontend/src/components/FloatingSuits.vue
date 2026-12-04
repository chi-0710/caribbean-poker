<script setup lang="ts">
withDefaults(defineProps<{ count?: number }>(), { count: 14 })

const SUITS = ['♠', '♥', '♦', '♣']

function seeded(i: number, salt: number) {
  const x = Math.sin(i * 9301 + salt * 49297) * 233280
  return x - Math.floor(x)
}

function itemStyle(i: number) {
  const size = 22 + seeded(i, 1) * 54
  return {
    left: `${seeded(i, 2) * 100}%`,
    top: `${seeded(i, 3) * 100}%`,
    fontSize: `${size}px`,
    animationDelay: `${-seeded(i, 4) * 6}s`,
    animationDuration: `${5 + seeded(i, 5) * 5}s`,
    opacity: 0.05 + seeded(i, 6) * 0.1,
    '--r': `${(seeded(i, 7) - 0.5) * 50}deg`,
  }
}
</script>

<template>
  <div class="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
    <span
      v-for="i in count"
      :key="i"
      class="absolute animate-float select-none font-serif"
      :class="i % 4 === 1 || i % 4 === 2 ? 'text-rose-400' : 'text-amber-200'"
      :style="itemStyle(i)"
    >
      {{ SUITS[i % 4] }}
    </span>
  </div>
</template>
