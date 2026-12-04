import axios from 'axios'
import type {
  AuthResponse,
  CaptchaChallenge,
  CaptchaScene,
  CareerStats,
  ChipLogItem,
  PaginatedChipLogs,
  PaginatedRoundHistory,
  QuickJoinResponse,
  ReliefClaimResult,
  ReliefStatus,
  RoomSummary,
  RoomUnlockResponse,
  RoomUpdatePayload,
  RoundHistoryItem,
  UserProfile,
} from '../types/game'

const APP_BASE = import.meta.env.BASE_URL.replace(/\/+$/, '')
const APP_BASE_SCOPE = APP_BASE
  ? APP_BASE.replace(/^\/+/, '').replace(/[^a-zA-Z0-9_-]/g, '_')
  : ''

export const API_BASE_URL = `${APP_BASE}/api`
export const WS_BASE_PATH = `${APP_BASE}/ws`
export const TOKEN_STORAGE_KEY = APP_BASE_SCOPE
  ? `poker_token_${APP_BASE_SCOPE}`
  : 'poker_token'

const ROOM_TOKEN_STORAGE_PREFIX = APP_BASE_SCOPE
  ? `poker_room_token_v2_${APP_BASE_SCOPE}_`
  : 'poker_room_token_v2_'

const OWNER_ROOM_PWD_HINT_PREFIX = APP_BASE_SCOPE
  ? `poker_owner_room_pwd_${APP_BASE_SCOPE}_`
  : 'poker_owner_room_pwd_'

function ownerRoomPwdKey(roomId: number): string {
  return `${OWNER_ROOM_PWD_HINT_PREFIX}${roomId}`
}

export function setOwnedRoomPasswordHint(roomId: number, password: string): void {
  try {
    if (password) {
      sessionStorage.setItem(ownerRoomPwdKey(roomId), password)
    } else {
      sessionStorage.removeItem(ownerRoomPwdKey(roomId))
    }
  } catch {
    // Ignore storage errors
  }
}

export function getOwnedRoomPasswordHint(roomId: number): string | null {
  try {
    return sessionStorage.getItem(ownerRoomPwdKey(roomId))
  } catch {
    return null
  }
}

export function clearOwnedRoomPasswordHint(roomId: number): void {
  try {
    sessionStorage.removeItem(ownerRoomPwdKey(roomId))
  } catch {
    // Ignore storage errors
  }
}

function roomTokenStorageKey(roomId: number): string {
  return `${ROOM_TOKEN_STORAGE_PREFIX}${roomId}`
}

export function getRoomToken(roomId: number): string | null {
  try {
    return sessionStorage.getItem(roomTokenStorageKey(roomId))
  } catch {
    return null
  }
}

export function setRoomToken(roomId: number, token: string): void {
  try {
    sessionStorage.setItem(roomTokenStorageKey(roomId), token)
  } catch {
    // Ignore storage quota/availability errors
  }
}

export function clearRoomToken(roomId: number): void {
  try {
    sessionStorage.removeItem(roomTokenStorageKey(roomId))
  } catch {
    // Ignore storage availability errors
  }
}

export function clearAllRoomTokens(): void {
  try {
    const keysToRemove: string[] = []
    for (let i = 0; i < sessionStorage.length; i += 1) {
      const key = sessionStorage.key(i)
      if (key && key.startsWith(ROOM_TOKEN_STORAGE_PREFIX)) {
        keysToRemove.push(key)
      }
    }
    for (const key of keysToRemove) {
      sessionStorage.removeItem(key)
    }
  } catch {
    // Ignore storage availability errors
  }
}

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15000,
})

let unauthorizedHandler: ((reason?: string) => void) | null = null

export function registerUnauthorizedHandler(handler: (reason?: string) => void) {
  unauthorizedHandler = handler
}

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_STORAGE_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status
    const url: string = error?.config?.url ?? ''
    const detail: string =
      typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : ''
    const isBannedResponse = status === 403 && detail.includes('账号已被封禁')
    if (
      (status === 401 || isBannedResponse) &&
      !url.includes('/auth/login') &&
      !url.includes('/auth/register') &&
      !url.includes('/auth/logout')
    ) {
      unauthorizedHandler?.(isBannedResponse ? detail : undefined)
    }
    return Promise.reject(error)
  }
)

export async function fetchCaptchaApi(scene: CaptchaScene): Promise<CaptchaChallenge> {
  const { data } = await api.get<CaptchaChallenge>('/auth/captcha', {
    params: { scene },
  })
  return data
}

export async function registerApi(payload: {
  username: string
  nickname: string
  password: string
  captcha_id?: string
  captcha_code?: string
}): Promise<AuthResponse> {
  const { data } = await api.post<AuthResponse>('/auth/register', payload)
  return data
}

export async function loginApi(payload: {
  username: string
  password: string
  captcha_id?: string
  captcha_code?: string
}): Promise<AuthResponse> {
  const { data } = await api.post<AuthResponse>('/auth/login', payload)
  return data
}

export async function guestLoginApi(payload?: {
  captcha_id?: string
  captcha_code?: string
}): Promise<AuthResponse> {
  const { data } = await api.post<AuthResponse>('/auth/guest', payload ?? {})
  return data
}

export async function upgradeGuestApi(payload: {
  username: string
  nickname: string
  password: string
  captcha_id?: string
  captcha_code?: string
}): Promise<AuthResponse> {
  const { data } = await api.post<AuthResponse>('/auth/upgrade-guest', payload)
  return data
}

export async function fetchMeApi(): Promise<UserProfile> {
  const { data } = await api.get<UserProfile>('/auth/me')
  return data
}

export async function logoutApi(): Promise<void> {
  await api.post('/auth/logout')
}

export async function fetchReliefStatusApi(): Promise<ReliefStatus> {
  const { data } = await api.get<ReliefStatus>('/auth/relief/status')
  return data
}

export async function claimReliefApi(): Promise<ReliefClaimResult> {
  const { data } = await api.post<ReliefClaimResult>('/auth/relief/claim')
  return data
}

export async function fetchRoomsApi(): Promise<RoomSummary[]> {
  const { data } = await api.get<RoomSummary[]>('/rooms')
  return data
}

export async function fetchRoomApi(roomId: number): Promise<RoomSummary> {
  const roomToken = getRoomToken(roomId)
  const headers = roomToken ? { 'X-Room-Token': roomToken } : undefined
  const { data } = await api.get<RoomSummary>(`/rooms/${roomId}`, { headers })
  return data
}

export async function unlockRoomApi(
  roomId: number,
  password: string
): Promise<RoomUnlockResponse> {
  const { data } = await api.post<RoomUnlockResponse>(`/rooms/${roomId}/unlock`, {
    password,
  })
  return data
}

export async function createRoomApi(payload: {
  name: string
  min_ante: number
  max_ante: number
  dealer_min_chips: number
  max_loss_per_round?: number | null
  betting_timeout_seconds?: number
  password?: string | null
}): Promise<RoomSummary> {
  const { data } = await api.post<RoomSummary>('/rooms', payload)
  return data
}

export async function quickJoinRoomApi(): Promise<QuickJoinResponse> {
  const { data } = await api.post<QuickJoinResponse>('/rooms/quick-join')
  return data
}

export async function startPracticeRoomApi(payload: {
  level: 'rookie' | 'standard'
  bot_players: number
}): Promise<QuickJoinResponse> {
  const { data } = await api.post<QuickJoinResponse>('/rooms/practice', payload)
  return data
}

export async function updateRoomApi(
  roomId: number,
  payload: RoomUpdatePayload
): Promise<RoomSummary> {
  const { data } = await api.patch<RoomSummary>(`/rooms/${roomId}`, payload)
  return data
}

export async function ownerKickUserApi(
  roomId: number,
  userId: number,
  reason = '房主已将你移出房间'
): Promise<{ status: string; message: string }> {
  const { data } = await api.post<{ status: string; message: string }>(`/rooms/${roomId}/kick`, {
    user_id: userId,
    reason,
  })
  return data
}

export async function deleteRoomApi(roomId: number): Promise<void> {
  await api.delete(`/rooms/${roomId}`)
}

export async function fetchCareerStatsApi(trendLimit = 50): Promise<CareerStats> {
  const { data } = await api.get<CareerStats>('/history/stats', {
    params: { trend_limit: trendLimit },
  })
  return data
}

export async function fetchRoundHistoryApi(limit = 20): Promise<RoundHistoryItem[]> {
  const { data } = await api.get<RoundHistoryItem[]>('/history/rounds', { params: { limit } })
  return data
}

export async function fetchRoundHistoryPagedApi(params: {
  limit?: number
  offset?: number
  role?: 'all' | 'dealer' | 'player'
  result?: 'all' | 'win' | 'lose' | 'push' | 'fold'
}): Promise<PaginatedRoundHistory> {
  const { data } = await api.get<PaginatedRoundHistory>('/history/rounds/paged', { params })
  return data
}

export async function fetchChipLogsApi(limit = 50): Promise<ChipLogItem[]> {
  const { data } = await api.get<ChipLogItem[]>('/history/chips', { params: { limit } })
  return data
}

export async function fetchChipLogsPagedApi(params: {
  limit?: number
  offset?: number
  biz_type?: string
}): Promise<PaginatedChipLogs> {
  const { data } = await api.get<PaginatedChipLogs>('/history/chips/paged', { params })
  return data
}

export default api
