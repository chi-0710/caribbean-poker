import type { DealerSeat, PlayerSeat, RulesConfig } from '../types/game'

export type DealerRiskLevel = 'empty' | 'safe' | 'warn' | 'danger' | 'below_min' | 'locked_win'

export interface SeatExposureItem {
  seatNo: number
  nickname: string
  isBot: boolean
  status: 'called' | 'pending' | 'folded' | 'unbet'
  ante: number
  bet: number
  regularPayout: number
  midHandPayout: number
  maxPayout: number
  handCappedOnMax: boolean
}

export interface DealerRiskMetrics {
  level: DealerRiskLevel
  badgeLabel: string
  badgeClass: string
  barClass: string
  /** 0..100 visual pressure meter (higher = tighter bankroll cushion / higher risk). */
  pressureRatio: number
  dealerChips: number
  dealerMinChips: number
  /** Positive = safe buffer above auto-step-down threshold; negative = already below threshold. */
  thresholdCushion: number
  /** Guaranteed profit already locked from folded seats this round. */
  lockedFoldGain: number
  /** Dealer payout pool = dealerChips + lockedFoldGain. */
  effectivePool: number
  /** Active non-folded seats that have placed an Ante in this round. */
  liveSeatCount: number
  calledSeatCount: number
  pendingSeatCount: number
  foldedSeatCount: number
  /** Gross payout if all live seats win 1:1 (High Card / Pair), respecting per-hand cap. */
  regularGrossPayout: number
  /** Net dealer loss in 1:1 all-lose scenario (after subtracting lockedFoldGain, capped at dealerChips). */
  regularNetLoss: number
  /** Gross payout if all live seats hit Flush (5:1) as a realistic mid-big-hand stress test. */
  midHandGrossPayout: number
  /** Net dealer loss in 5:1 Flush stress scenario (capped at dealerChips). */
  midHandNetLoss: number
  /** Raw theoretical payout if all live seats hit top paytable hand (100:1 Royal Flush), after per-hand cap. */
  extremeRawPayout: number
  /** Actual worst-case net dealer loss after per-hand cap AND bankroll bust protection (<= dealerChips). */
  actualMaxNetLoss: number
  /** True when the room's per-hand cap limits the extreme payout. */
  cappedByHandLimit: boolean
  /** True when the extreme payout exceeds effectivePool and would trigger bankroll cap (bust to 0). */
  canBustOnExtreme: boolean
  /** True when a regular 1:1 all-lose round would drop dealer balance below dealer_min_chips. */
  regularDropsBelowMin: boolean
  /** True when waiting phase shows projected exposure from seated/ready players at max affordable ante. */
  isProjectedWaiting: boolean
  projectedSeatCount: number
  maxPaytableMultiplier: number
  handCapPerSeat: number | null
  summaryHint: string
  seats: SeatExposureItem[]
}

function capPerHand(rawProfit: number, handCap: number | null): number {
  return handCap != null ? Math.min(rawProfit, handCap) : rawProfit
}

export function computeDealerRisk(
  dealer: DealerSeat | null,
  players: readonly (PlayerSeat | null)[],
  rules: RulesConfig,
  phase: string
): DealerRiskMetrics {
  const minChips = rules.dealer_min_chips
  const callMult = rules.call_bet_multiplier || 2
  const minBalanceMult = rules.min_balance_multiplier_for_ante || 3
  const handCap = rules.max_loss_per_round ?? null
  const maxPaytableMultiplier = rules.paytable.reduce(
    (max, row) => Math.max(max, row.multiplier),
    100
  )

  if (!dealer) {
    return {
      level: 'empty',
      badgeLabel: '暂无庄家',
      badgeClass: 'bg-slate-800 text-slate-400 border-slate-700',
      barClass: 'bg-slate-600',
      pressureRatio: 0,
      dealerChips: 0,
      dealerMinChips: minChips,
      thresholdCushion: -minChips,
      lockedFoldGain: 0,
      effectivePool: 0,
      liveSeatCount: 0,
      calledSeatCount: 0,
      pendingSeatCount: 0,
      foldedSeatCount: 0,
      regularGrossPayout: 0,
      regularNetLoss: 0,
      midHandGrossPayout: 0,
      midHandNetLoss: 0,
      extremeRawPayout: 0,
      actualMaxNetLoss: 0,
      cappedByHandLimit: false,
      canBustOnExtreme: false,
      regularDropsBelowMin: false,
      isProjectedWaiting: false,
      projectedSeatCount: 0,
      maxPaytableMultiplier,
      handCapPerSeat: handCap,
      summaryHint: `需 ≥ ${minChips.toLocaleString()} 筹码可抢庄`,
      seats: [],
    }
  }

  const dealerChips = Math.max(0, dealer.chips)
  const thresholdCushion = dealerChips - minChips
  const seated = players.filter((p): p is PlayerSeat => p !== null)

  let lockedFoldGain = 0
  let liveSeatCount = 0
  let calledSeatCount = 0
  let pendingSeatCount = 0
  let foldedSeatCount = 0
  let regularGrossPayout = 0
  let midHandGrossPayout = 0
  let extremeRawPayout = 0
  let cappedByHandLimit = false
  let isProjectedWaiting = false
  let projectedSeatCount = 0
  const seats: SeatExposureItem[] = []

  const isLivePhase = phase === 'BETTING' || phase === 'ACTION'

  if (isLivePhase) {
    for (const p of seated) {
      if (!p.in_round) continue
      if (p.ante <= 0) {
        // Still waiting to place Ante during BETTING: project at min_ante..max_affordable_ante?
        // Track as unbet so dealer sees who hasn't bet yet without inflating confirmed exposure.
        seats.push({
          seatNo: p.seat_no,
          nickname: p.nickname,
          isBot: p.is_bot,
          status: 'unbet',
          ante: 0,
          bet: 0,
          regularPayout: 0,
          midHandPayout: 0,
          maxPayout: 0,
          handCappedOnMax: false,
        })
        continue
      }
      if (p.action === 'fold' || p.action === 'timeout_fold') {
        foldedSeatCount += 1
        lockedFoldGain += p.ante
        seats.push({
          seatNo: p.seat_no,
          nickname: p.nickname,
          isBot: p.is_bot,
          status: 'folded',
          ante: p.ante,
          bet: 0,
          regularPayout: 0,
          midHandPayout: 0,
          maxPayout: 0,
          handCappedOnMax: false,
        })
        continue
      }

      liveSeatCount += 1
      const isCalled = p.action === 'call'
      if (isCalled) calledSeatCount += 1
      else pendingSeatCount += 1

      const effectiveBet = p.bet > 0 ? p.bet : p.ante * callMult
      const rawRegular = p.ante + effectiveBet * 1
      const rawMid = p.ante + effectiveBet * 5
      const rawExtreme = p.ante + effectiveBet * maxPaytableMultiplier

      const regPayout = capPerHand(rawRegular, handCap)
      const midPayout = capPerHand(rawMid, handCap)
      const maxPayout = capPerHand(rawExtreme, handCap)
      const seatHandCapped = handCap != null && rawExtreme > handCap
      if (seatHandCapped) cappedByHandLimit = true

      regularGrossPayout += regPayout
      midHandGrossPayout += midPayout
      extremeRawPayout += maxPayout

      seats.push({
        seatNo: p.seat_no,
        nickname: p.nickname,
        isBot: p.is_bot,
        status: isCalled ? 'called' : 'pending',
        ante: p.ante,
        bet: effectiveBet,
        regularPayout: regPayout,
        midHandPayout: midPayout,
        maxPayout,
        handCappedOnMax: seatHandCapped,
      })
    }
  } else if (phase === 'WAITING') {
    isProjectedWaiting = true
    const readyPlayers = seated.filter((p) => p.is_ready)
    const targetPlayers = readyPlayers.length > 0 ? readyPlayers : seated
    projectedSeatCount = targetPlayers.length
    for (const p of targetPlayers) {
      const maxAffordableAnte = Math.min(rules.max_ante, Math.floor(p.chips / minBalanceMult))
      if (maxAffordableAnte < rules.min_ante) continue
      const projBet = maxAffordableAnte * callMult
      const rawRegular = maxAffordableAnte + projBet * 1
      const rawMid = maxAffordableAnte + projBet * 5
      const rawExtreme = maxAffordableAnte + projBet * maxPaytableMultiplier

      const regPayout = capPerHand(rawRegular, handCap)
      const midPayout = capPerHand(rawMid, handCap)
      const maxPayout = capPerHand(rawExtreme, handCap)
      const seatHandCapped = handCap != null && rawExtreme > handCap
      if (seatHandCapped) cappedByHandLimit = true

      regularGrossPayout += regPayout
      midHandGrossPayout += midPayout
      extremeRawPayout += maxPayout

      seats.push({
        seatNo: p.seat_no,
        nickname: p.nickname,
        isBot: p.is_bot,
        status: 'pending',
        ante: maxAffordableAnte,
        bet: projBet,
        regularPayout: regPayout,
        midHandPayout: midPayout,
        maxPayout,
        handCappedOnMax: seatHandCapped,
      })
    }
  }

  const effectivePool = dealerChips + lockedFoldGain
  const regularPayable = Math.min(regularGrossPayout, effectivePool)
  const regularNetLoss = Math.max(0, regularPayable - lockedFoldGain)
  const midPayable = Math.min(midHandGrossPayout, effectivePool)
  const midHandNetLoss = Math.max(0, midPayable - lockedFoldGain)
  const extremePayable = Math.min(extremeRawPayout, effectivePool)
  const actualMaxNetLoss = Math.max(0, extremePayable - lockedFoldGain)

  const canBustOnExtreme = extremeRawPayout > effectivePool && extremeRawPayout > 0
  const regularDropsBelowMin = dealerChips - regularNetLoss < minChips && regularNetLoss > 0
  const midDropsBelowMin = dealerChips - midHandNetLoss < minChips && midHandNetLoss > 0

  // Determine intuitive risk level
  let level: DealerRiskLevel = 'safe'
  let badgeLabel = '风险可控'
  let badgeClass = 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
  let barClass = 'bg-gradient-to-r from-emerald-500 to-teal-300'
  let summaryHint = `下庄余量 +${thresholdCushion.toLocaleString()}，资金充裕`

  if (dealerChips < minChips) {
    level = 'below_min'
    badgeLabel = '低于门槛'
    badgeClass = 'bg-rose-500/20 text-rose-200 border-rose-500/55'
    barClass = 'bg-gradient-to-r from-rose-600 to-rose-400'
    summaryHint = `余额不足上庄门槛 ${minChips.toLocaleString()}，本局后自动下庄`
  } else if (isLivePhase && liveSeatCount === 0 && foldedSeatCount > 0 && seats.every((s) => s.status === 'folded')) {
    level = 'locked_win'
    badgeLabel = '已锁稳赚'
    badgeClass = 'bg-emerald-500/25 text-emerald-200 border-emerald-400/60'
    barClass = 'bg-gradient-to-r from-emerald-400 to-amber-300'
    summaryHint = `全员已弃牌，本局 0 赔付风险并锁定 +${lockedFoldGain.toLocaleString()}`
  } else if (
    regularDropsBelowMin ||
    (dealerChips > 0 && regularNetLoss >= dealerChips * 0.35)
  ) {
    level = 'danger'
    badgeLabel = '高风险预警'
    badgeClass = 'bg-rose-500/20 text-rose-200 border-rose-500/55'
    barClass = 'bg-gradient-to-r from-rose-600 to-orange-400'
    summaryHint = regularDropsBelowMin
      ? `常规全赔 (-${regularNetLoss.toLocaleString()}) 将跌破上庄门槛 ${minChips.toLocaleString()}`
      : `常规 1:1 敞口占余额 ${Math.round((regularNetLoss / Math.max(dealerChips, 1)) * 100)}%，请注意控险`
  } else if (
    midDropsBelowMin ||
    (dealerChips > 0 && midHandNetLoss >= dealerChips * 0.45) ||
    (handCap != null && dealerChips - actualMaxNetLoss < minChips && actualMaxNetLoss > 0)
  ) {
    level = 'warn'
    badgeLabel = '敞口偏高'
    badgeClass = 'bg-amber-500/20 text-amber-200 border-amber-400/55'
    barClass = 'bg-gradient-to-r from-amber-500 to-orange-400'
    summaryHint =
      handCap != null
        ? `满封顶赔付 (-${actualMaxNetLoss.toLocaleString()}) 可能逼近下庄线或触发爆仓`
        : `若闲家命中同花/大牌 (-${midHandNetLoss.toLocaleString()}+) 将明显压缩安全余量`
  } else if (isProjectedWaiting && projectedSeatCount > 0) {
    summaryHint = `按 ${projectedSeatCount} 席满底注预估：常规 ≤ -${regularNetLoss.toLocaleString()}，余量 +${thresholdCushion.toLocaleString()}`
  } else if (liveSeatCount > 0) {
    summaryHint =
      handCap != null
        ? `当前 ${liveSeatCount} 席存活，单手封顶保护上限 -${actualMaxNetLoss.toLocaleString()}`
        : `当前 ${liveSeatCount} 席存活，常规敞口 -${regularNetLoss.toLocaleString()}（无单手封顶）`
  }

  // Visual pressure bar (0..100): reflects how much of dealer's cushion/bankroll is exposed
  let pressureRatio = 14
  if (level === 'below_min') {
    pressureRatio = 100
  } else if (level === 'locked_win') {
    pressureRatio = 8
  } else if (dealerChips > 0) {
    const regShare = (regularNetLoss / dealerChips) * 100
    const midShare = (midHandNetLoss / dealerChips) * 100
    pressureRatio = Math.min(100, Math.max(12, Math.round(Math.max(regShare * 1.4, midShare * 0.55))))
  }

  return {
    level,
    badgeLabel,
    badgeClass,
    barClass,
    pressureRatio,
    dealerChips,
    dealerMinChips: minChips,
    thresholdCushion,
    lockedFoldGain,
    effectivePool,
    liveSeatCount,
    calledSeatCount,
    pendingSeatCount,
    foldedSeatCount,
    regularGrossPayout,
    regularNetLoss,
    midHandGrossPayout,
    midHandNetLoss,
    extremeRawPayout,
    actualMaxNetLoss,
    cappedByHandLimit,
    canBustOnExtreme,
    regularDropsBelowMin,
    isProjectedWaiting,
    projectedSeatCount,
    maxPaytableMultiplier,
    handCapPerSeat: handCap,
    summaryHint,
    seats,
  }
}
