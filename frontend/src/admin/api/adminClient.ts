import axios from 'axios'
import type {
  AdminAbortRoundRequest,
  AdminAbortRoundResponse,
  AdminActionResponse,
  AdminAdjustChipsRequest,
  AdminAdjustChipsResponse,
  AdminAuditLogItem,
  AdminAuditLogsQuery,
  AdminBanUserRequest,
  AdminBanUserResponse,
  AdminCaptchaChallenge,
  AdminChangePasswordRequest,
  AdminChipLogItem,
  AdminChipLogsQuery,
  AdminForceCloseRoomRequest,
  AdminForceCloseRoomResponse,
  AdminHealthResponse,
  AdminKickUserResponse,
  AdminLoginRequest,
  AdminLoginResponse,
  AdminProfile,
  AdminReopenRoomRequest,
  AdminResetUserPasswordRequest,
  AdminRoomCreateRequest,
  AdminRoomItem,
  AdminRoomsQuery,
  AdminRoomUpdateRequest,
  AdminRoundDetail,
  AdminRoundItem,
  AdminRoundsQuery,
  AdminTableSnapshot,
  AdminUnbanUserRequest,
  AdminUserDetail,
  AdminUserItem,
  AdminUsersQuery,
  DashboardOverview,
  PaginatedResponse,
} from '../types/admin'

const rawAdminBase = import.meta.env.BASE_URL || '/'
const normalizedAdminBase = rawAdminBase.endsWith('/') ? rawAdminBase : `${rawAdminBase}/`
export const ADMIN_API_BASE_URL = `${normalizedAdminBase}api/admin`
export const ADMIN_TOKEN_STORAGE_KEY = 'caribbean_admin_token'

const adminApi = axios.create({
  baseURL: ADMIN_API_BASE_URL,
  timeout: 15000,
})

let unauthorizedHandler: (() => void) | null = null

export function registerAdminUnauthorizedHandler(handler: () => void) {
  unauthorizedHandler = handler
}

adminApi.interceptors.request.use((config) => {
  const token = localStorage.getItem(ADMIN_TOKEN_STORAGE_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

adminApi.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status
    const url: string = error?.config?.url ?? ''
    if (
      status === 401 &&
      !url.includes('/auth/login') &&
      !url.includes('/auth/logout') &&
      !url.includes('/auth/change-password')
    ) {
      unauthorizedHandler?.()
    }
    return Promise.reject(error)
  }
)

function cleanParams<T extends object>(params?: T): Record<string, unknown> {
  if (!params) return {}
  const out: Record<string, unknown> = {}
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && val !== '') {
      out[key] = val
    }
  }
  return out
}

// ---------- Health & Auth ----------

export async function fetchAdminHealthApi(): Promise<AdminHealthResponse> {
  const { data } = await adminApi.get<AdminHealthResponse>('/health')
  return data
}

export async function fetchAdminCaptchaApi(): Promise<AdminCaptchaChallenge> {
  const { data } = await adminApi.get<AdminCaptchaChallenge>('/auth/captcha')
  return data
}

export async function adminLoginApi(payload: AdminLoginRequest): Promise<AdminLoginResponse> {
  const { data } = await adminApi.post<AdminLoginResponse>('/auth/login', payload)
  return data
}

export async function adminLogoutApi(): Promise<AdminActionResponse> {
  const { data } = await adminApi.post<AdminActionResponse>('/auth/logout')
  return data
}

export async function fetchAdminMeApi(): Promise<AdminProfile> {
  const { data } = await adminApi.get<AdminProfile>('/auth/me')
  return data
}

export async function adminChangePasswordApi(
  payload: AdminChangePasswordRequest
): Promise<AdminActionResponse> {
  const { data } = await adminApi.post<AdminActionResponse>('/auth/change-password', payload)
  return data
}

// ---------- Dashboard ----------

export async function fetchDashboardOverviewApi(): Promise<DashboardOverview> {
  const { data } = await adminApi.get<DashboardOverview>('/dashboard/overview')
  return data
}

// ---------- Users ----------

export async function fetchAdminUsersApi(
  query?: AdminUsersQuery
): Promise<PaginatedResponse<AdminUserItem>> {
  const { data } = await adminApi.get<PaginatedResponse<AdminUserItem>>('/users', {
    params: cleanParams(query),
  })
  return data
}

export async function fetchAdminUserDetailApi(userId: number): Promise<AdminUserDetail> {
  const { data } = await adminApi.get<AdminUserDetail>(`/users/${userId}`)
  return data
}

export async function banUserApi(
  userId: number,
  payload: AdminBanUserRequest
): Promise<AdminBanUserResponse> {
  const { data } = await adminApi.post<AdminBanUserResponse>(`/users/${userId}/ban`, payload)
  return data
}

export async function unbanUserApi(
  userId: number,
  payload: AdminUnbanUserRequest = {}
): Promise<AdminUserItem> {
  const { data } = await adminApi.post<AdminUserItem>(`/users/${userId}/unban`, payload)
  return data
}

export async function resetUserPasswordApi(
  userId: number,
  payload: AdminResetUserPasswordRequest
): Promise<AdminActionResponse> {
  const { data } = await adminApi.post<AdminActionResponse>(
    `/users/${userId}/reset-password`,
    payload
  )
  return data
}

export async function adjustUserChipsApi(
  userId: number,
  payload: AdminAdjustChipsRequest
): Promise<AdminAdjustChipsResponse> {
  const { data } = await adminApi.post<AdminAdjustChipsResponse>(
    `/users/${userId}/adjust-chips`,
    payload
  )
  return data
}

// ---------- Rooms & Live Tables ----------

export async function fetchAdminRoomsApi(
  query?: AdminRoomsQuery
): Promise<PaginatedResponse<AdminRoomItem>> {
  const { data } = await adminApi.get<PaginatedResponse<AdminRoomItem>>('/rooms', {
    params: cleanParams(query),
  })
  return data
}

export async function createAdminRoomApi(payload: AdminRoomCreateRequest): Promise<AdminRoomItem> {
  const { data } = await adminApi.post<AdminRoomItem>('/rooms', payload)
  return data
}

export async function updateAdminRoomApi(
  roomId: number,
  payload: AdminRoomUpdateRequest
): Promise<AdminRoomItem> {
  const { data } = await adminApi.patch<AdminRoomItem>(`/rooms/${roomId}`, payload)
  return data
}

export async function forceCloseRoomApi(
  roomId: number,
  payload: AdminForceCloseRoomRequest = {}
): Promise<AdminForceCloseRoomResponse> {
  const { data } = await adminApi.post<AdminForceCloseRoomResponse>(
    `/rooms/${roomId}/force-close`,
    payload
  )
  return data
}

export async function reopenRoomApi(
  roomId: number,
  payload: AdminReopenRoomRequest = {}
): Promise<AdminRoomItem> {
  const { data } = await adminApi.post<AdminRoomItem>(`/rooms/${roomId}/reopen`, payload)
  return data
}

export async function fetchAdminTableApi(roomId: number): Promise<AdminTableSnapshot> {
  const { data } = await adminApi.get<AdminTableSnapshot>(`/tables/${roomId}`)
  return data
}

export async function abortTableRoundApi(
  roomId: number,
  payload: AdminAbortRoundRequest = {}
): Promise<AdminAbortRoundResponse> {
  const { data } = await adminApi.post<AdminAbortRoundResponse>(
    `/tables/${roomId}/abort-round`,
    payload
  )
  return data
}

export async function kickTableUserApi(
  roomId: number,
  userId: number,
  reason?: string
): Promise<AdminKickUserResponse> {
  const payload = reason && reason.trim() ? { reason: reason.trim() } : {}
  const { data } = await adminApi.post<AdminKickUserResponse>(
    `/tables/${roomId}/kick/${userId}`,
    payload
  )
  return data
}

// ---------- Rounds, Chip Logs, Audit Logs ----------

export async function fetchAdminRoundsApi(
  query?: AdminRoundsQuery
): Promise<PaginatedResponse<AdminRoundItem>> {
  const { data } = await adminApi.get<PaginatedResponse<AdminRoundItem>>('/rounds', {
    params: cleanParams(query),
  })
  return data
}

export async function fetchAdminRoundDetailApi(roundId: number): Promise<AdminRoundDetail> {
  const { data } = await adminApi.get<AdminRoundDetail>(`/rounds/${roundId}`)
  return data
}

export async function fetchAdminChipLogsApi(
  query?: AdminChipLogsQuery
): Promise<PaginatedResponse<AdminChipLogItem>> {
  const { data } = await adminApi.get<PaginatedResponse<AdminChipLogItem>>('/chip-logs', {
    params: cleanParams(query),
  })
  return data
}

export async function fetchAdminAuditLogsApi(
  query?: AdminAuditLogsQuery
): Promise<PaginatedResponse<AdminAuditLogItem>> {
  const { data } = await adminApi.get<PaginatedResponse<AdminAuditLogItem>>('/audit-logs', {
    params: cleanParams(query),
  })
  return data
}

export default adminApi
