export interface PaginatedResponse<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface AdminActionResponse {
  status: string
  message: string
}

export interface AdminHealthResponse {
  status: string
  app: string
  role?: string
}

// ---------- Auth & Admin Account ----------

export interface AdminCaptchaChallenge {
  captcha_id: string
  image_data: string
  expires_in: number
  scene: string
  enabled: boolean
}

export interface AdminLoginRequest {
  username: string
  password: string
  captcha_id?: string
  captcha_code?: string
}

export interface AdminProfile {
  id: number
  username: string
  display_name: string
  role: string
  is_active: boolean
  last_login_at: string | null
  created_at: string
}

export interface AdminLoginResponse {
  access_token: string
  token_type: string
  expires_in: number
  admin: AdminProfile
}

export interface AdminChangePasswordRequest {
  current_password: string
  new_password: string
}

// ---------- Dashboard Overview ----------

export interface DashboardRoomOnlineItem {
  room_id: number
  room_name: string
  phase: string
  has_dealer: boolean
  dealer_nickname: string | null
  player_count: number
  max_players: number
  online_connections: number
  online_users: number
}

export interface DashboardOverview {
  total_users: number
  banned_users: number
  today_new_users: number
  total_chips_in_circulation: number
  online_connections: number
  online_users_count: number
  active_rooms_count: number
  playing_tables_count: number
  today_rounds_count: number
  total_rounds_count: number
  today_dealer_net_profit: number
  live_rooms: DashboardRoomOnlineItem[]
  server_time: string
}

// ---------- Chip Logs ----------

export interface AdminChipLogItem {
  id: number
  user_id: number
  username: string
  nickname: string
  round_id: number | null
  change_amount: number
  balance_after: number
  biz_type: string
  remark: string
  created_at: string
}

// ---------- Users Management ----------

export interface AdminUserItem {
  id: number
  username: string
  nickname: string
  chips: number
  is_bot: boolean
  is_banned: boolean
  banned_reason: string | null
  banned_at: string | null
  token_version: number
  is_online: boolean
  seated_room_id: number | null
  created_at: string
}

export interface AdminUserStats {
  rounds_played: number
  rounds_as_dealer: number
  rounds_as_player: number
  total_net_profit: number
  total_admin_adjust: number
}

export interface AdminUserDetail extends AdminUserItem {
  stats: AdminUserStats
  recent_chip_logs: AdminChipLogItem[]
}

export interface AdminBanUserRequest {
  reason: string
}

export interface AdminBanUserResponse {
  user: AdminUserItem
  table_action: 'none' | 'removed_immediately' | 'leave_after_round' | string
  disconnected_connections: number
}

export interface AdminUnbanUserRequest {
  reason?: string | null
}

export interface AdminResetUserPasswordRequest {
  new_password: string
}

export interface AdminAdjustChipsRequest {
  delta: number
  reason: string
}

export interface AdminAdjustChipsResponse {
  user_id: number
  username: string
  chips_before: number
  delta: number
  chips_after: number
  chip_log_id: number
  reason: string
  dealer_auto_stood_down: boolean
}

// ---------- Rooms & Live Tables ----------

export interface AdminRoomItem {
  id: number
  name: string
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round: number | null
  betting_timeout_seconds: number
  room_type?: string
  status: string
  is_private: boolean
  created_by: number | null
  creator_username: string | null
  has_dealer: boolean
  dealer_nickname: string | null
  player_count: number
  max_players: number
  phase: string
  online_connections: number
  created_at: string
}

export interface AdminRoomCreateRequest {
  name: string
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round?: number | null
  betting_timeout_seconds?: number
  password?: string | null
}

export interface AdminRoomUpdateRequest {
  name?: string | null
  min_ante?: number | null
  max_ante?: number | null
  dealer_min_chips?: number | null
  max_loss_per_round?: number | null
  clear_max_loss_per_round?: boolean
  betting_timeout_seconds?: number | null
  password?: string | null
  clear_password?: boolean
}

export interface AdminForceCloseRoomRequest {
  reason?: string
}

export interface AdminForceCloseRoomResponse {
  room_id: number
  closed: boolean
  aborted_round_id: number | null
  refunded_users: Record<string, number>
  total_refunded: number
  disconnected_connections: number
}

export interface AdminReopenRoomRequest {
  reason?: string
}

export interface AdminTableDealerSeat {
  seat_no: number
  user_id: number
  username: string
  nickname: string
  chips: number
  is_ready: boolean
  is_bot: boolean
  leave_after_round: boolean
  online: boolean
  cards: (string | null)[]
  hand_rank?: string | null
  qualified?: boolean | null
}

export interface AdminTablePlayerSeat {
  seat_no: number
  user_id: number
  username: string
  nickname: string
  chips: number
  is_ready: boolean
  is_bot: boolean
  in_round: boolean
  leave_after_round: boolean
  online: boolean
  ante: number
  bet: number
  action: string | null
  cards: (string | null)[]
  hand_rank?: string | null
}

export interface AdminTableSnapshot {
  room_id: number
  room_name: string
  status: string
  is_private: boolean
  phase: string
  round_seq: number
  current_round_id: number | null
  deadline_ts: number | null
  server_now_ts: number
  notice: string
  closed: boolean
  created_by: number | null
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round: number | null
  betting_timeout_seconds: number
  live_cards_masked?: boolean
  online_connections: number
  online_user_ids: number[]
  dealer: AdminTableDealerSeat | null
  players: (AdminTablePlayerSeat | null)[]
  last_settlement: Record<string, unknown> | null
}

export interface AdminAbortRoundRequest {
  reason?: string
}

export interface AdminAbortRoundResponse {
  room_id: number
  aborted_phase: string
  aborted_round_id: number | null
  refunded_users: Record<string, number>
  total_refunded: number
}

export interface AdminKickUserRequest {
  user_id: number
  reason?: string
}

export interface AdminKickUserResponse {
  room_id: number
  user_id: number
  was_seated: boolean
  role: string | null
  seat_no: number | null
  disconnected_connections: number
}

// ---------- Game Rounds ----------

export interface AdminRoundPlayerOut {
  user_id: number
  username: string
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

export interface AdminRoundItem {
  id: number
  room_id: number
  room_name: string
  dealer_user_id: number
  dealer_username: string
  dealer_nickname: string
  dealer_hand_rank: string | null
  dealer_qualified: boolean
  dealer_capped: boolean
  dealer_net_profit: number
  player_count: number
  status: string
  started_at: string
  settled_at: string | null
}

export interface AdminRoundDetail extends AdminRoundItem {
  dealer_cards: string[]
  players: AdminRoundPlayerOut[]
  chip_logs: AdminChipLogItem[]
}

// ---------- Audit Logs ----------

export interface AdminAuditLogItem {
  id: number
  admin_id: number | null
  admin_username: string
  action: string
  target_type: string
  target_id: string | null
  detail: Record<string, unknown> | null
  ip_address: string
  created_at: string
}

// ---------- Query Params ----------

export interface AdminUsersQuery {
  q?: string
  is_banned?: boolean | null
  include_bots?: boolean
  limit?: number
  offset?: number
}

export interface AdminRoomsQuery {
  status?: string
  q?: string
  limit?: number
  offset?: number
}

export interface AdminRoundsQuery {
  room_id?: number
  user_id?: number
  status?: string
  start_time?: string
  end_time?: string
  limit?: number
  offset?: number
}

export interface AdminChipLogsQuery {
  user_id?: number
  round_id?: number
  biz_type?: string
  start_time?: string
  end_time?: string
  limit?: number
  offset?: number
}

export interface AdminAuditLogsQuery {
  admin_username?: string
  action?: string
  target_type?: string
  start_time?: string
  end_time?: string
  limit?: number
  offset?: number
}
