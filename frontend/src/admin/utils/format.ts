import axios from 'axios'

export interface BadgeMeta {
  label: string
  cls: string
}

export function formatNumber(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '0'
  return val.toLocaleString('zh-CN')
}

export function formatSignedNumber(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '0'
  if (val > 0) return `+${val.toLocaleString('zh-CN')}`
  return val.toLocaleString('zh-CN')
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

export function toIsoOrUndefined(localDateTimeValue: string): string | undefined {
  const trimmed = localDateTimeValue.trim()
  if (!trimmed) return undefined
  const parsed = new Date(trimmed)
  if (Number.isNaN(parsed.getTime())) return undefined
  return parsed.toISOString()
}

export function extractApiError(err: unknown, fallback = '操作失败，请稍后重试'): string {
  if (axios.isAxiosError(err)) {
    const status = err.response?.status
    const detail = err.response?.data?.detail
    if (status === 429) {
      const retryAfter = err.response?.headers?.['retry-after']
      const base = typeof detail === 'string' && detail ? detail : '请求过于频繁，请稍后再试'
      return retryAfter ? `${base}（请在 ${retryAfter} 秒后重试）` : base
    }
    if (typeof detail === 'string' && detail.trim()) {
      return detail
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string; loc?: (string | number)[] }
      if (first?.msg) {
        return first.msg.replace(/^Value error,\s*/i, '')
      }
    }
    if (err.code === 'ECONNABORTED') {
      return '请求超时，请检查管理端服务状态'
    }
    if (!err.response) {
      return '无法连接到管理端服务（端口 8002），请检查服务是否启动'
    }
  }
  if (err instanceof Error && err.message) {
    return err.message
  }
  return fallback
}

export function phaseBadge(phase: string | null | undefined): BadgeMeta {
  const p = (phase || 'WAITING').toUpperCase()
  switch (p) {
    case 'WAITING':
      return { label: '等待中', cls: 'bg-slate-800 text-slate-300 border-slate-700' }
    case 'BETTING':
      return { label: '下注中', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' }
    case 'ACTION':
      return { label: '决策中', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' }
    case 'SHOWDOWN':
      return { label: '摊牌结算', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' }
    default:
      return { label: p, cls: 'bg-slate-800 text-slate-300 border-slate-700' }
  }
}

export function roomStatusBadge(status: string): BadgeMeta {
  const s = status.toLowerCase()
  if (s === 'active') {
    return { label: '开放中', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' }
  }
  if (s === 'closed') {
    return { label: '已关闭', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' }
  }
  return { label: status, cls: 'bg-slate-800 text-slate-300 border-slate-700' }
}

export function roundStatusBadge(status: string): BadgeMeta {
  const s = status.toLowerCase()
  if (s === 'settled') {
    return { label: '已结算', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' }
  }
  if (s === 'in_progress') {
    return { label: '进行中', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' }
  }
  if (s === 'aborted') {
    return { label: '已中止', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' }
  }
  return { label: status, cls: 'bg-slate-800 text-slate-300 border-slate-700' }
}

export function resultCodeBadge(code: string): BadgeMeta {
  switch (code) {
    case 'player_win':
      return { label: '闲家胜', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' }
    case 'dealer_win':
      return { label: '庄家胜', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' }
    case 'dealer_not_qualified':
      return { label: '庄家不合格', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' }
    case 'push':
      return { label: '平局', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' }
    case 'fold':
      return { label: '弃牌', cls: 'bg-slate-800 text-slate-400 border-slate-700' }
    default:
      return { label: code || '-', cls: 'bg-slate-800 text-slate-300 border-slate-700' }
  }
}

export function actionLabel(action: string | null | undefined): string {
  switch (action) {
    case 'call':
      return '加注(Call)'
    case 'fold':
      return '弃牌(Fold)'
    case 'timeout_fold':
      return '超时弃牌'
    default:
      return action || '待决策'
  }
}

export function bizTypeBadge(bizType: string): BadgeMeta {
  const key = bizType.toUpperCase()
  switch (key) {
    case 'ADMIN_ADJUST':
      return { label: '后台调账', cls: 'bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/40' }
    case 'RELIEF_GRANT':
      return { label: '破产救济', cls: 'bg-amber-500/20 text-amber-200 border-amber-400/50' }
    case 'GUEST_INIT':
      return { label: '游客初始', cls: 'bg-cyan-500/15 text-cyan-200 border-cyan-400/40' }
    case 'REGISTER_BONUS':
    case 'INIT_BONUS':
      return { label: '注册赠送', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' }
    case 'ANTE_BET':
      return { label: '底注扣除', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' }
    case 'CALL_BET':
      return { label: '加注扣除', cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40' }
    case 'ROUND_SETTLE':
      return { label: '牌局结算', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' }
    case 'REFUND':
      return { label: '异常退款', cls: 'bg-teal-500/15 text-teal-300 border-teal-500/40' }
    default:
      return { label: bizType, cls: 'bg-slate-800 text-slate-300 border-slate-700' }
  }
}

export const BIZ_TYPE_OPTIONS = [
  { value: '', label: '全部业务类型' },
  { value: 'ADMIN_ADJUST', label: 'ADMIN_ADJUST (后台调账)' },
  { value: 'RELIEF_GRANT', label: 'RELIEF_GRANT (破产救济)' },
  { value: 'GUEST_INIT', label: 'GUEST_INIT (游客初始)' },
  { value: 'ROUND_SETTLE', label: 'ROUND_SETTLE (牌局结算)' },
  { value: 'ANTE_BET', label: 'ANTE_BET (底注扣除)' },
  { value: 'CALL_BET', label: 'CALL_BET (加注扣除)' },
  { value: 'REFUND', label: 'REFUND (异常退款)' },
  { value: 'REGISTER_BONUS', label: 'REGISTER_BONUS (注册赠送)' },
]

export const AUDIT_TARGET_TYPES = [
  { value: '', label: '全部目标类型' },
  { value: 'admin', label: 'admin (管理员)' },
  { value: 'user', label: 'user (玩家用户)' },
  { value: 'room', label: 'room (房间)' },
  { value: 'table', label: 'table (牌桌)' },
  { value: 'round', label: 'round (对局)' },
]
