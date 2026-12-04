<script setup lang="ts">
import { computed, ref } from 'vue'
import type {
  PlayerSeat,
  RoomStatePayload,
  RoundSettlementInfo,
  TableEventLog,
} from '../types/game'

const props = withDefaults(
  defineProps<{
    state: RoomStatePayload
    myPlayerSeat: PlayerSeat | null
    myUserId: number | null
    firstEmptySeatNo: number | null
    bumpableBotSeatNo?: number | null
    botPlayerSeatNos: number[]
    muted: boolean
    volume?: number
    pendingAction?: string | null
    eventLogs: TableEventLog[]
    lastSettlement: RoundSettlementInfo | null
    lastSettlementRoundSeq?: number | null
    seatNicknames: Record<number, string>
    dealerNickname: string
  }>(),
  { bumpableBotSeatNo: null, volume: 0.75, pendingAction: null, lastSettlementRoundSeq: null }
)

const isLastSettlementAllFolded = computed(() => {
  const s = props.lastSettlement
  if (!s || s.players.length === 0) return false
  return s.players.every((p) => p.action === 'fold' || p.action === 'timeout_fold' || p.result_code === 'fold')
})

const isActionPending = computed(() => props.pendingAction !== null)

const emit = defineEmits<{
  sitDealer: []
  sitPlayer: [seatNo: number]
  toggleReady: []
  summonBotDealer: []
  dismissBotDealer: []
  addBotPlayer: [seatNo: number]
  dismissAllBots: []
  toggleMute: []
  updateVolume: [volume: number]
  openPaytable: []
  clearLogs: []
}>()

const logFilter = ref<'all' | 'settle'>('all')

const filteredLogs = computed(() => {
  if (logFilter.value === 'settle') {
    return props.eventLogs.filter((e) => e.category === 'settle' || e.category === 'phase')
  }
  return props.eventLogs
})

const canSummonBotDealer = computed(() => !props.state.dealer && props.state.phase === 'WAITING')
const canDismissBotDealer = computed(() => Boolean(props.state.dealer?.is_bot && !props.state.dealer.leave_after_round))
const canAddBotPlayer = computed(() => props.firstEmptySeatNo !== null)
const canDismissBots = computed(() => props.botPlayerSeatNos.length > 0)
const preferredSitSeatNo = computed(() => props.firstEmptySeatNo ?? props.bumpableBotSeatNo)
const isQuickSitBumpingBot = computed(
  () => props.firstEmptySeatNo === null && props.bumpableBotSeatNo !== null
)
const canQuickSitPlayer = computed(() => props.state.my_role === null && preferredSitSeatNo.value !== null)
const isQuickDealerBumpingBot = computed(
  () => Boolean(props.state.dealer?.is_bot && props.state.phase === 'WAITING')
)
const canQuickSitDealer = computed(
  () =>
    (!props.state.dealer || isQuickDealerBumpingBot.value) &&
    (props.state.my_role === null || (props.state.my_role === 'player' && props.state.phase === 'WAITING'))
)

function formatMiniCard(code: string) {
  if (!code || code.length !== 2) return { rank: '?', suit: '', red: false }
  const r = code[0].toUpperCase() === 'T' ? '10' : code[0].toUpperCase()
  const s = code[1].toUpperCase()
  switch (s) {
    case 'S':
      return { rank: r, suit: '♠', red: false }
    case 'H':
      return { rank: r, suit: '♥', red: true }
    case 'D':
      return { rank: r, suit: '♦', red: true }
    case 'C':
      return { rank: r, suit: '♣', red: false }
    default:
      return { rank: r, suit: '?', red: false }
  }
}

function eventAccent(item: TableEventLog) {
  if (item.highlight === 'win') return 'border-l-emerald-400 bg-emerald-500/[0.08] text-emerald-100'
  if (item.highlight === 'warn') return 'border-l-rose-400 bg-rose-500/[0.08] text-rose-100'
  if (item.highlight === 'lose') return 'border-l-rose-400 bg-rose-500/[0.06] text-rose-200'
  switch (item.category) {
    case 'phase':
      return 'border-l-amber-400 bg-amber-500/[0.07] text-amber-100'
    case 'bet':
      return 'border-l-amber-300/70 bg-black/25 text-slate-200'
    case 'action':
      return 'border-l-sky-400/80 bg-sky-500/[0.06] text-sky-100'
    case 'settle':
      return 'border-l-emerald-400/80 bg-emerald-500/[0.06] text-slate-100'
    default:
      return 'border-l-slate-600 bg-black/20 text-slate-300'
  }
}

function eventIcon(category: TableEventLog['category']) {
  const map: Record<TableEventLog['category'], string> = {
    seat: '💺',
    phase: '🔔',
    bet: '🪙',
    action: '🎯',
    settle: '🏆',
    system: '⚡',
  }
  return map[category]
}

function playerLabel(userId: number, seatNo: number) {
  return props.seatNicknames[userId] || `闲家 #${seatNo}`
}

function actionText(action: string) {
  if (action === 'call') return '加注'
  if (action === 'timeout_fold') return '超时弃'
  if (action === 'fold') return '弃牌'
  return action
}

function handleQuickSit() {
  if (preferredSitSeatNo.value !== null) {
    emit('sitPlayer', preferredSitSeatNo.value)
  }
}

function handleVolumeInput(event: Event) {
  const val = Number((event.target as HTMLInputElement).value)
  if (Number.isFinite(val)) {
    emit('updateVolume', Math.max(0, Math.min(1, val / 100)))
  }
}

function handleAddBot() {
  if (props.firstEmptySeatNo !== null) {
    emit('addBotPlayer', props.firstEmptySeatNo)
  }
}
</script>

<template>
  <aside class="table-side-panel h-full flex flex-col border-l border-amber-400/15 overflow-hidden p-3.5 gap-3.5">
    <!-- Section 1: Quick Table Controls -->
    <section class="side-card rounded-2xl p-3.5 shrink-0 space-y-2.5">
      <div class="flex items-center justify-between">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          快捷桌控
        </h3>
        <span class="text-[10px] text-slate-400">
          AI 在桌 {{ (state.dealer?.is_bot ? 1 : 0) + botPlayerSeatNos.length }} 位
        </span>
      </div>

      <!-- Seat shortcuts -->
      <div class="grid grid-cols-2 gap-2">
        <button
          v-if="canQuickSitPlayer"
          :disabled="isActionPending"
          class="btn py-2 px-2.5 rounded-xl text-[11px] font-extrabold disabled:opacity-55 disabled:cursor-not-allowed"
          :class="isQuickSitBumpingBot ? 'btn-gold' : 'btn-emerald'"
          @click="handleQuickSit"
        >
          {{
            pendingAction === 'sit_player'
              ? '入座中…'
              : isQuickSitBumpingBot
                ? `👑 顶替 AI #${preferredSitSeatNo}`
                : `💺 一键入座 #${preferredSitSeatNo}`
          }}
        </button>
        <button
          v-else-if="state.my_role === 'player' && state.phase === 'WAITING' && myPlayerSeat"
          :disabled="isActionPending"
          class="btn py-2 px-2.5 rounded-xl text-[11px] font-extrabold disabled:opacity-55 disabled:cursor-not-allowed"
          :class="myPlayerSeat.is_ready ? 'bg-emerald-500/20 border border-emerald-400/50 text-emerald-200' : 'btn-gold'"
          @click="$emit('toggleReady')"
        >
          {{ pendingAction === 'toggle_ready' ? '同步中…' : myPlayerSeat.is_ready ? '✓ 已准备' : '⚡ 一键准备' }}
        </button>
        <button
          v-if="canQuickSitDealer"
          :disabled="isActionPending"
          class="btn btn-gold py-2 px-2.5 rounded-xl text-[11px] font-extrabold disabled:opacity-55 disabled:cursor-not-allowed"
          @click="$emit('sitDealer')"
        >
          {{
            pendingAction === 'sit_dealer'
              ? '抢庄中…'
              : isQuickDealerBumpingBot
                ? '👑 顶替 AI 抢庄'
                : state.my_role === 'player'
                  ? '👑 换位抢庄'
                  : '👑 一键抢庄'
          }}
        </button>

        <!-- AI Dealer Control -->
        <button
          v-if="canSummonBotDealer"
          :disabled="isActionPending"
          class="btn btn-cyan py-2 px-2.5 rounded-xl text-[11px] font-bold disabled:opacity-55 disabled:cursor-not-allowed"
          @click="$emit('summonBotDealer')"
        >
          {{ pendingAction === 'summon_bot_dealer' ? '🤖 召唤中…' : '🤖 召唤 AI 荷官' }}
        </button>
        <button
          v-else-if="canDismissBotDealer"
          :disabled="isActionPending"
          class="btn btn-danger-ghost py-2 px-2.5 rounded-xl text-[11px] font-semibold disabled:opacity-55 disabled:cursor-not-allowed"
          @click="$emit('dismissBotDealer')"
        >
          {{ pendingAction === 'dismiss_bot_dealer' ? '处理中…' : '请离 AI 荷官' }}
        </button>

        <!-- AI Player Controls -->
        <button
          :disabled="!canAddBotPlayer || isActionPending"
          class="btn btn-cyan py-2 px-2.5 rounded-xl text-[11px] font-bold disabled:opacity-35 disabled:cursor-not-allowed"
          @click="handleAddBot"
        >
          {{ pendingAction === 'add_bot_player' ? '添加中…' : '＋ 添加 AI 牌手' }}
        </button>
        <button
          :disabled="!canDismissBots || isActionPending"
          class="btn btn-danger-ghost py-2 px-2.5 rounded-xl text-[11px] font-semibold disabled:opacity-35 disabled:cursor-not-allowed"
          @click="$emit('dismissAllBots')"
        >
          {{ pendingAction === 'dismiss_all_bots' ? '遣散中…' : `遣散 AI (${botPlayerSeatNos.length})` }}
        </button>
      </div>

      <!-- Sound & Rule Quick Actions -->
      <div class="space-y-2 pt-1 border-t border-white/5">
        <div class="grid grid-cols-2 gap-2">
          <button
            class="btn btn-ghost py-1.5 px-2.5 rounded-xl text-[11px] font-semibold flex items-center justify-center gap-1.5"
            @click="$emit('toggleMute')"
          >
            <span>{{ muted ? '🔇' : '🔊' }}</span>
            <span>{{ muted ? '音效已静音' : '牌桌音效开' }}</span>
          </button>
          <button
            class="btn py-1.5 px-2.5 rounded-xl text-[11px] font-semibold bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/35 text-amber-200 flex items-center justify-center gap-1.5"
            @click="$emit('openPaytable')"
          >
            <span>📖</span>
            <span>规则与赔率</span>
          </button>
        </div>
        <div class="flex items-center gap-2 px-2.5 py-1.5 rounded-xl bg-black/30 border border-white/5">
          <span class="text-[10px] text-slate-400 shrink-0">音量</span>
          <input
            type="range"
            min="0"
            max="100"
            step="5"
            :value="muted ? 0 : Math.round(volume * 100)"
            aria-label="调节牌桌音量"
            class="flex-1 h-1.5 accent-amber-400 cursor-pointer"
            @input="handleVolumeInput"
          />
          <span class="w-8 text-right text-[10px] font-mono text-amber-200 shrink-0">
            {{ muted ? 0 : Math.round(volume * 100) }}%
          </span>
        </div>
      </div>
    </section>

    <!-- Section 2: Last Showdown Replay Card -->
    <section class="side-card rounded-2xl p-3.5 shrink-0">
      <div class="flex items-center justify-between mb-2">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          最近摊牌回放
        </h3>
        <span v-if="lastSettlement" class="text-[10px] font-mono text-slate-400">
          {{
            lastSettlementRoundSeq
              ? `第 ${lastSettlementRoundSeq} 局 · #${lastSettlement.round_id}`
              : `局 #${lastSettlement.round_id}`
          }}
        </span>
      </div>

      <div v-if="lastSettlement" class="space-y-2.5">
        <!-- Dealer replay summary -->
        <div class="rounded-xl bg-black/35 border border-amber-400/20 p-2.5 space-y-2">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 font-bold text-[10px]">庄</span>
              <span class="font-bold text-white truncate">{{ seatNicknames[lastSettlement.dealer_user_id] || dealerNickname }}</span>
              <span class="text-slate-400 truncate">{{ lastSettlement.dealer_hand_rank_zh }}</span>
            </div>
            <span
              class="font-mono font-black shrink-0"
              :class="lastSettlement.dealer_net_profit >= 0 ? 'text-emerald-300' : 'text-rose-300'"
            >
              {{ lastSettlement.dealer_net_profit >= 0 ? '+' : '' }}{{ lastSettlement.dealer_net_profit.toLocaleString() }}
            </span>
          </div>

          <div class="flex items-center justify-between gap-1.5">
            <div class="flex items-center gap-1">
              <span
                v-for="(c, idx) in lastSettlement.dealer_cards"
                :key="idx"
                class="inline-flex items-center justify-center px-1.5 py-0.5 rounded-md bg-slate-100 text-[10px] font-black shadow-sm border border-slate-300 leading-none"
                :class="formatMiniCard(c).red ? 'text-rose-600' : 'text-slate-900'"
              >
                {{ formatMiniCard(c).rank }}{{ formatMiniCard(c).suit }}
              </span>
            </div>
            <span
              class="text-[9px] px-1.5 py-0.5 rounded-full font-bold border shrink-0"
              :class="
                lastSettlement.dealer_capped
                  ? lastSettlement.cap_reason === 'hand_limit' && !lastSettlement.bankroll_capped
                    ? 'bg-amber-500/20 text-amber-200 border-amber-400/60'
                    : 'bg-rose-500/20 text-rose-200 border-rose-500/50'
                  : isLastSettlementAllFolded
                    ? 'bg-emerald-500/15 text-emerald-200 border-emerald-500/40'
                    : lastSettlement.dealer_qualified
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                      : 'bg-slate-700/70 text-slate-300 border-slate-600'
              "
            >
              {{
                lastSettlement.dealer_capped
                  ? (lastSettlement.hand_capped && lastSettlement.bankroll_capped) ||
                    lastSettlement.cap_reason === 'both'
                    ? '双重封顶'
                    : lastSettlement.cap_reason === 'hand_limit' || lastSettlement.hand_capped
                      ? '单手封顶'
                      : '爆仓封顶'
                  : isLastSettlementAllFolded
                    ? '全员弃牌'
                    : lastSettlement.dealer_qualified
                      ? '够格'
                      : '不够格'
              }}
            </span>
          </div>
        </div>

        <!-- Players replay list -->
        <div class="space-y-1 max-h-28 overflow-y-auto thin-scrollbar pr-0.5">
          <div
            v-for="p in lastSettlement.players"
            :key="`${lastSettlement.round_id}-${p.seat_no}`"
            class="flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg text-[11px] border"
            :class="
              myUserId && p.user_id === myUserId
                ? 'bg-amber-500/15 border-amber-400/40'
                : 'bg-black/20 border-white/5'
            "
          >
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="font-mono text-[10px] text-slate-500">#{{ p.seat_no }}</span>
              <span class="font-semibold text-slate-100 truncate">{{ playerLabel(p.user_id, p.seat_no) }}</span>
              <span class="text-[10px] text-slate-400 truncate">{{ p.hand_rank_zh }} · {{ actionText(p.action) }}</span>
            </div>
            <span
              class="font-mono font-bold shrink-0"
              :class="p.net_profit > 0 ? 'text-emerald-300' : p.net_profit < 0 ? 'text-rose-300' : 'text-sky-300'"
            >
              {{ p.net_profit > 0 ? '+' : '' }}{{ p.net_profit.toLocaleString() }}
            </span>
          </div>
        </div>
      </div>

      <div v-else class="rounded-xl bg-black/25 border border-dashed border-white/10 py-5 text-center text-[11px] text-slate-500">
        暂无摊牌记录，完成首局后展示详细回放
      </div>
    </section>

    <!-- Section 3: Live Event Feed -->
    <section class="side-card rounded-2xl p-3.5 flex-1 min-h-0 flex flex-col">
      <div class="flex items-center justify-between gap-2 mb-2 shrink-0">
        <h3 class="text-xs font-extrabold tracking-wider text-amber-200 flex items-center gap-1.5">
          <span class="w-1.5 h-3.5 rounded-full bg-gradient-to-b from-amber-300 to-amber-600" />
          实时战况播报
        </h3>
        <div class="flex items-center gap-1">
          <button
            class="px-2 py-0.5 rounded-md text-[10px] font-semibold transition-colors"
            :class="logFilter === 'all' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-slate-200'"
            @click="logFilter = 'all'"
          >
            全部
          </button>
          <button
            class="px-2 py-0.5 rounded-md text-[10px] font-semibold transition-colors"
            :class="logFilter === 'settle' ? 'bg-amber-400/20 text-amber-200 border border-amber-400/40' : 'text-slate-400 hover:text-slate-200'"
            @click="logFilter = 'settle'"
          >
            结算
          </button>
          <button
            v-if="eventLogs.length > 0"
            class="ml-0.5 px-1.5 py-0.5 rounded-md text-[10px] text-slate-500 hover:text-rose-300 transition-colors"
            title="清空播报"
            @click="$emit('clearLogs')"
          >
            清空
          </button>
        </div>
      </div>

      <div class="flex-1 min-h-0 overflow-y-auto thin-scrollbar space-y-1.5 pr-1">
        <div
          v-if="filteredLogs.length === 0"
          class="h-full flex items-center justify-center text-[11px] text-slate-500 py-8 text-center"
        >
          牌局动态将在此实时播报…
        </div>
        <div
          v-for="item in filteredLogs"
          :key="item.id"
          class="rounded-xl border-l-2 px-2.5 py-2 text-[11px] leading-relaxed transition-colors"
          :class="eventAccent(item)"
        >
          <div class="flex items-center justify-between gap-2 text-[10px] opacity-70 mb-0.5">
            <span class="flex items-center gap-1 font-mono">
              <span>{{ eventIcon(item.category) }}</span>
              <span v-if="item.roundSeq > 0" class="px-1 py-px rounded bg-black/30 text-amber-200/80">R{{ item.roundSeq }}</span>
            </span>
            <span class="font-mono">{{ item.time }}</span>
          </div>
          <p class="break-words">{{ item.text }}</p>
        </div>
      </div>
    </section>
  </aside>
</template>
