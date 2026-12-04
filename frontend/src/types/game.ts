export interface UserProfile {
  id: number
  username: string
  nickname: string
  chips: number
  created_at: string
  is_guest?: boolean
}

export interface AuthResponse {
  access_token: string
  token_type: string
  user: UserProfile
}

export type CaptchaScene = 'login' | 'register' | 'guest' | 'upgrade_guest'

export interface CaptchaChallenge {
  captcha_id: string
  image_data: string
  expires_in: number
  scene: string
  enabled: boolean
}

export interface ReliefStatus {
  enabled: boolean
  eligible: boolean
  reason: string | null
  chips: number
  threshold: number
  grant_amount: number
  daily_limit: number
  claimed_today: number
  remaining_today: number
  in_active_round: boolean
  next_reset_at: string
}

export interface ReliefClaimResult {
  granted_amount: number
  chips: number
  claimed_today: number
  remaining_today: number
  daily_limit: number
  next_reset_at: string
  message: string
}

export interface RoomSummary {
  id: number
  name: string
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round: number | null
  betting_timeout_seconds: number
  room_type?: string
  status: string
  created_at: string
  has_dealer: boolean
  dealer_nickname: string | null
  player_count: number
  max_players: number
  phase: string
  is_private: boolean
  created_by: number | null
  has_access: boolean
}

export interface RoomUnlockResponse {
  room_id: number
  room_token: string
  expires_in: number
}

export interface PaytableRow {
  category: string
  name_en: string
  name_zh: string
  multiplier: number
}

export interface TableReactionOption {
  id: string
  emoji: string
  text: string
  group: 'emoji' | 'phrase' | string
}

export interface TableReactionEvent {
  id: number
  user_id: number
  nickname: string
  role: 'dealer' | 'player' | null
  seat_no: number | null
  is_bot: boolean
  reaction_id: string
  emoji: string
  text: string
  ts: number
}

export interface RulesConfig {
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round: number | null
  call_bet_multiplier: number
  min_balance_multiplier_for_ante: number
  max_players: number
  dealer_qualify_rule: string
  dealer_cap_rule: string
  quick_chips: number[]
  betting_timeout_seconds: number
  action_timeout_seconds: number
  paytable: PaytableRow[]
  reactions?: TableReactionOption[]
}

export interface DealerSeat {
  seat_no: 0
  user_id: number
  username: string
  nickname: string
  chips: number
  is_ready: boolean
  is_bot: boolean
  leave_after_round: boolean
  online: boolean
  cards: (string | null)[]
}

export interface PlayerSeat {
  seat_no: number
  user_id: number
  username: string
  nickname: string
  chips: number
  is_ready: boolean
  is_bot: boolean
  bot_persona?: string | null
  bot_persona_label?: string | null
  in_round: boolean
  leave_after_round: boolean
  online: boolean
  ante: number
  bet: number
  action: 'call' | 'fold' | 'timeout_fold' | null
  cards: (string | null)[]
}

export interface PlayerSettlementInfo {
  user_id: number
  seat_no: number
  cards: string[]
  ante: number
  bet: number
  action: string
  hand_rank_zh: string
  result_code: 'fold' | 'dealer_not_qualified' | 'player_win' | 'dealer_win' | 'push'
  expected_profit: number
  actual_profit: number
  return_principal?: number
  total_return: number
  net_profit: number
}

export interface RoundSettlementInfo {
  round_id: number
  dealer_user_id: number
  dealer_cards: string[]
  dealer_hand_rank_zh: string
  dealer_hand_rank_en: string
  dealer_qualified: boolean
  dealer_capped: boolean
  cap_reason?: 'bankroll' | 'hand_limit' | 'both' | null
  dealer_net_profit: number
  dealer_chips_before?: number
  dealer_chips_after: number
  collected_from_losers?: number
  dealer_payout_pool?: number
  total_expected_profit?: number
  total_paid_profit?: number
  hand_capped?: boolean
  bankroll_capped?: boolean
  players: PlayerSettlementInfo[]
}

export interface RoomStatePayload {
  room_id: number
  room_name: string
  phase: 'WAITING' | 'BETTING' | 'ACTION' | 'SHOWDOWN'
  round_seq: number
  deadline_ts: number | null
  server_now_ts: number
  notice: string
  my_role: 'dealer' | 'player' | null
  my_seat_no: number | null
  my_hand_hint: string | null
  created_by?: number | null
  is_room_owner?: boolean
  rules: RulesConfig
  dealer: DealerSeat | null
  players: (PlayerSeat | null)[]
  last_settlement: RoundSettlementInfo | null
}

export interface ChipLogItem {
  id: number
  round_id: number | null
  change_amount: number
  balance_after: number
  biz_type: string
  remark: string
  created_at: string
}

export interface RoundHistoryPlayer {
  user_id: number
  nickname: string
  seat_no: number
  cards: string[]
  ante_amount: number
  bet_amount: number
  action: string
  hand_rank: string | null
  expected_profit: number
  actual_profit: number
  net_profit: number
  result_code: string
}

export interface RoundHistoryItem {
  id: number
  room_id: number
  room_name: string
  dealer_user_id: number
  dealer_nickname: string
  dealer_cards: string[]
  dealer_hand_rank: string | null
  dealer_qualified: boolean
  dealer_capped: boolean
  dealer_net_profit: number
  status: string
  started_at: string
  settled_at: string | null
  players: RoundHistoryPlayer[]
}

export interface RoundResultCapDetail {
  reason: 'hand_limit' | 'bankroll' | 'both'
  expected: number
  actual: number
  dealerPool?: number
}

export interface RoundResultBanner {
  id: number
  kind: 'win' | 'not_qualified_win' | 'fold' | 'lose' | 'push'
  amount: number
  title: string
  subtitle: string
  tier?: 'normal' | 'medium' | 'mega'
  capDetail?: RoundResultCapDetail
}

export type ShowdownPace = 'standard' | 'fast'

export type ShowdownStage = 'idle' | 'lock' | 'reveal' | 'qualify' | 'collect' | 'payout' | 'summary'

export interface ShowdownChipFlow {
  key: number
  direction: 'to-dealer' | 'to-player'
  label: string
  amount: number
  seatNo?: number
  tier?: 'normal' | 'medium' | 'mega'
}

export interface ShowdownPresentation {
  active: boolean
  roundId: number | null
  stage: ShowdownStage
  dealerRevealedCount: number
  dealerFifthSuspense: boolean
  dealerSorted: boolean
  qualifyRevealed: boolean
  dealerResultRevealed: boolean
  dealerDisplayChips: number | null
  losersCollected: boolean
  activeSeatNo: number | null
  revealedSeats: Record<number, boolean>
  revealedCardsSeats: Record<number, boolean>
  playerDisplayChips: Record<number, number>
  stageNotice: string | null
  bigHandTier: 'none' | 'medium' | 'mega'
  chipFlow: ShowdownChipFlow | null
}

export type TableEventCategory = 'seat' | 'phase' | 'bet' | 'action' | 'settle' | 'system'

export interface TableEventLog {
  id: number
  roundSeq: number
  time: string
  category: TableEventCategory
  text: string
  highlight?: 'win' | 'lose' | 'warn' | 'info'
}

export interface SessionRoundRecord {
  roundId: number
  roundSeq: number
  role: 'dealer' | 'player'
  handRank: string
  netProfit: number
  resultCode: string
  dealerQualified: boolean
  dealerCapped: boolean
  timestamp: string
}

export interface OtherRoomSeatConflict {
  code: 'ALREADY_SEATED_OTHER_ROOM' | 'CANNOT_FORCE_LEAVE_OTHER_ROOM'
  message: string
  otherRoomId: number
  otherRoomName: string
  otherRoomPhase: string
  canForceLeave: boolean
  targetAction: 'sit_dealer' | 'sit_player'
  targetSeatNo: number | null
}

export interface QuickJoinResponse {
  room_id: number
  room_name: string
  auto_sit: boolean
  suggested_seat_no: number | null
  reason: string
}

export interface RoomUpdatePayload {
  name?: string
  min_ante?: number
  max_ante?: number
  dealer_min_chips?: number
  max_loss_per_round?: number | null
  clear_max_loss_per_round?: boolean
  betting_timeout_seconds?: number
  password_mode?: 'keep' | 'set' | 'clear'
  password?: string | null
}

export interface CareerTrendPoint {
  round_id: number
  settled_at: string | null
  role: 'dealer' | 'player'
  hand_rank: string | null
  net_profit: number
  cumulative_profit: number
}

export interface CareerStats {
  total_rounds: number
  rounds_as_dealer: number
  rounds_as_player: number
  wins: number
  losses: number
  pushes: number
  folds: number
  win_rate: number
  total_net_profit: number
  dealer_net_profit: number
  player_net_profit: number
  best_single_win: number
  worst_single_loss: number
  best_hand_rank: string | null
  current_streak: number
  max_win_streak: number
  hand_rank_counts: Record<string, number>
  trend_baseline_profit: number
  trend_points: CareerTrendPoint[]
}

export interface PaginatedRoundHistory {
  items: RoundHistoryItem[]
  total: number
  limit: number
  offset: number
  has_more: boolean
}

export interface PaginatedChipLogs {
  items: ChipLogItem[]
  total: number
  limit: number
  offset: number
  has_more: boolean
}

