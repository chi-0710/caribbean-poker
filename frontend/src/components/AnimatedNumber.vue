<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    value: number
    duration?: number
    signed?: boolean
  }>(),
  { duration: 700, signed: false }
)

const display = ref(props.value)
const flash = ref<'up' | 'down' | null>(null)
let raf = 0
let flashTimer: number | null = null

function format(n: number) {
  const rounded = Math.round(n)
  const s = rounded.toLocaleString()
  return props.signed && rounded > 0 ? `+${s}` : s
}

watch(
  () => props.value,
  (to, from) => {
    cancelAnimationFrame(raf)
    if (from === undefined || to === from) {
      display.value = to
      return
    }
    flash.value = to > from ? 'up' : 'down'
    if (flashTimer) window.clearTimeout(flashTimer)
    flashTimer = window.setTimeout(() => (flash.value = null), props.duration + 400)

    const start = performance.now()
    const startVal = display.value
    const delta = to - startVal
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / props.duration)
      const eased = 1 - Math.pow(1 - t, 3)
      display.value = startVal + delta * eased
      if (t < 1) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
  }
)

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  if (flashTimer) window.clearTimeout(flashTimer)
})
</script>

<template>
  <span
    class="tabular-nums transition-[color,text-shadow] duration-300"
    :class="flash === 'up' ? 'text-emerald-300 [text-shadow:0_0_12px_rgba(52,211,153,0.7)]' : flash === 'down' ? 'text-rose-300 [text-shadow:0_0_12px_rgba(251,113,133,0.6)]' : ''"
  >{{ format(display) }}</span>
</template>
