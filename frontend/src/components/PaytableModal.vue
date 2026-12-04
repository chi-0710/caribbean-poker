<script setup lang="ts">
import type { RulesConfig } from '../types/game'

defineProps<{
  open: boolean
  rules: RulesConfig
}>()

defineEmits<{
  close: []
}>()
</script>

<template>
  <Transition name="modal">
    <div
      v-if="open"
      class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
      @click.self="$emit('close')"
    >
      <div class="modal-panel glass-panel gold-border rounded-3xl max-w-lg w-full p-6 max-h-[90vh] overflow-y-auto">
        <div class="flex items-center justify-between mb-4">
          <h3 class="text-lg font-display font-black text-gold-gradient">加勒比扑克规则与赔率表</h3>
          <button
            class="w-8 h-8 rounded-full flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 hover:rotate-90 transition-all duration-300"
            @click="$emit('close')"
          >
            ✕
          </button>
        </div>

        <div class="space-y-2 text-xs text-slate-300 mb-4 bg-black/30 border border-white/5 p-3.5 rounded-2xl leading-relaxed">
          <p><span class="text-amber-300 font-semibold">庄家够格条件：</span>{{ rules.dealer_qualify_rule }}。不够格时闲家底注赢 1:1，加注退还。</p>
          <p><span class="text-amber-300 font-semibold">加注规则：</span>看牌后可选择弃牌（输底注）或跟注加注（{{ rules.call_bet_multiplier }}×底注）。</p>
          <p><span class="text-amber-300 font-semibold">真人坐庄风控：</span>上庄需 ≥ {{ rules.dealer_min_chips }} 筹码；{{ rules.dealer_cap_rule }}。</p>
        </div>

        <table class="w-full text-sm border-collapse">
          <thead>
            <tr class="border-b border-slate-700 text-slate-400 text-left text-xs">
              <th class="py-2">闲家胜出牌型</th>
              <th class="py-2">英文名称</th>
              <th class="py-2 text-right">加注(Bet)赔率</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(row, i) in rules.paytable"
              :key="row.category"
              class="border-b border-white/5 hover:bg-amber-400/5 transition-colors animate-fade-up"
              :style="{ animationDelay: `${i * 40}ms` }"
            >
              <td class="py-2 font-medium text-slate-100">{{ row.name_zh }}</td>
              <td class="py-2 text-slate-400 text-xs">{{ row.name_en }}</td>
              <td class="py-2 text-right font-mono font-black text-amber-300">{{ row.multiplier }} : 1</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </Transition>
</template>
