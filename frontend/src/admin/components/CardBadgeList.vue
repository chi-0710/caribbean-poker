<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    cards: (string | null)[]
    emptyText?: string
  }>(),
  {
    emptyText: '-',
  }
)

function parseCard(code: string | null) {
  if (!code || code.length < 2) {
    return { hidden: true, rank: '?', suit: '', red: false }
  }
  const rankRaw = code[0].toUpperCase()
  const suitRaw = code[1].toUpperCase()
  const rank = rankRaw === 'T' ? '10' : rankRaw
  switch (suitRaw) {
    case 'S':
      return { hidden: false, rank, suit: '♠', red: false }
    case 'H':
      return { hidden: false, rank, suit: '♥', red: true }
    case 'D':
      return { hidden: false, rank, suit: '♦', red: true }
    case 'C':
      return { hidden: false, rank, suit: '♣', red: false }
    default:
      return { hidden: false, rank, suit: suitRaw, red: false }
  }
}
</script>

<template>
  <div v-if="props.cards && props.cards.length > 0" class="flex flex-wrap items-center gap-1">
    <span
      v-for="(card, idx) in props.cards"
      :key="idx"
      class="inline-flex h-7 min-w-[2rem] items-center justify-center rounded border px-1.5 font-mono text-xs font-bold shadow-sm"
      :class="
        parseCard(card).hidden
          ? 'border-amber-500/35 bg-rose-950/70 text-amber-300'
          : parseCard(card).red
            ? 'border-slate-300 bg-white text-rose-600'
            : 'border-slate-300 bg-white text-slate-900'
      "
      :title="parseCard(card).hidden ? '暗牌（防作弊脱敏）' : card || ''"
    >
      <template v-if="parseCard(card).hidden">🂠</template>
      <template v-else>{{ parseCard(card).rank }}{{ parseCard(card).suit }}</template>
    </span>
  </div>
  <span v-else class="text-xs text-slate-500">{{ emptyText }}</span>
</template>
