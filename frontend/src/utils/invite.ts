export interface InviteShareOptions {
  roomId: number
  roomName: string
  inviteUrl: string
  minAnte?: number
  maxAnte?: number
  dealerMinChips?: number
  maxLossPerRound?: number | null
  bettingTimeoutSeconds?: number
  seatedCount?: number
  maxTotalSeats?: number
  isPrivate?: boolean
  includePassword?: boolean
  passwordText?: string | null
}

export function buildInviteShareText(opts: InviteShareOptions): string {
  const lines: string[] = [
    `♠️ 来局加勒比扑克！我在【${opts.roomName}】(#${opts.roomId}) 等你开战`,
  ]
  const metaParts: string[] = []
  if (opts.minAnte !== undefined && opts.maxAnte !== undefined) {
    metaParts.push(`底注 ${opts.minAnte.toLocaleString()}~${opts.maxAnte.toLocaleString()}`)
  }
  if (opts.dealerMinChips !== undefined) {
    metaParts.push(`上庄 ≥ ${opts.dealerMinChips.toLocaleString()}`)
  }
  if (opts.maxLossPerRound != null) {
    metaParts.push(`单手封顶 ${opts.maxLossPerRound.toLocaleString()}`)
  }
  if (opts.bettingTimeoutSeconds !== undefined) {
    metaParts.push(`下注 ${opts.bettingTimeoutSeconds}s`)
  }
  if (metaParts.length > 0) {
    lines.push(`🪙 规则：${metaParts.join(' ｜ ')}`)
  }
  if (opts.seatedCount !== undefined) {
    const total = opts.maxTotalSeats ?? 7
    lines.push(`👥 当前在座：${opts.seatedCount}/${total} 人（1 庄 + 6 闲，最高 100:1 赔率）`)
  }
  if (opts.isPrivate) {
    if (opts.includePassword && opts.passwordText) {
      lines.push(`🔑 私密房口令：${opts.passwordText}`)
    } else {
      lines.push(`🔒 私密房间（口令请私信获取）`)
    }
  }
  lines.push(`👉 点击直达牌桌：${opts.inviteUrl}`)
  return lines.join('\n')
}

export async function copyToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fallback below
    }
  }
  try {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  } catch {
    return false
  }
}
