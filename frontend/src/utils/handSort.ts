export type HandCategoryKey =
  | 'royal_flush'
  | 'straight_flush'
  | 'four_of_a_kind'
  | 'full_house'
  | 'flush'
  | 'straight'
  | 'three_of_a_kind'
  | 'two_pair'
  | 'one_pair'
  | 'high_card'

export type FoldGuardLevel = 'none' | 'ak_high' | 'strong'

export interface AnalyzedHand {
  /** Cards sorted for readability; unchanged when face-down cards are present. */
  sortedCards: (string | null)[]
  category: HandCategoryKey | null
  /** Specific Chinese label (distinguishes "A-K 高牌" from "高牌"). */
  labelZh: string | null
  isAKHigh: boolean
  isQualified: boolean
  /** Exact card codes (as passed in) that form the core hand structure. */
  keyCards: Set<string>
  foldGuard: FoldGuardLevel
}

const RANK_MAP: Record<string, number> = {
  '2': 2,
  '3': 3,
  '4': 4,
  '5': 5,
  '6': 6,
  '7': 7,
  '8': 8,
  '9': 9,
  T: 10,
  J: 11,
  Q: 12,
  K: 13,
  A: 14,
}

const SUIT_ORDER: Record<string, number> = {
  S: 4,
  H: 3,
  C: 2,
  D: 1,
}

const CATEGORY_LABELS_ZH: Record<HandCategoryKey, string> = {
  royal_flush: '皇家同花顺',
  straight_flush: '同花顺',
  four_of_a_kind: '四条',
  full_house: '葫芦',
  flush: '同花',
  straight: '顺子',
  three_of_a_kind: '三条',
  two_pair: '两对',
  one_pair: '一对',
  high_card: '高牌',
}

const EXACT_HAND_LABEL_MAP: Record<string, HandCategoryKey> = {
  royal_flush: 'royal_flush',
  'royal flush': 'royal_flush',
  皇家同花顺: 'royal_flush',
  straight_flush: 'straight_flush',
  'straight flush': 'straight_flush',
  同花顺: 'straight_flush',
  four_of_a_kind: 'four_of_a_kind',
  'four of a kind': 'four_of_a_kind',
  四条: 'four_of_a_kind',
  full_house: 'full_house',
  'full house': 'full_house',
  葫芦: 'full_house',
  flush: 'flush',
  同花: 'flush',
  straight: 'straight',
  顺子: 'straight',
  three_of_a_kind: 'three_of_a_kind',
  'three of a kind': 'three_of_a_kind',
  三条: 'three_of_a_kind',
  two_pair: 'two_pair',
  'two pair': 'two_pair',
  两对: 'two_pair',
  one_pair: 'one_pair',
  'one pair': 'one_pair',
  一对: 'one_pair',
  high_card: 'high_card',
  'high card': 'high_card',
  高牌: 'high_card',
  'a-k 高牌': 'high_card',
  'a-k高牌': 'high_card',
  'a-k high': 'high_card',
  'a-k high card': 'high_card',
}

const FULL_HOUSE_OR_HIGHER = new Set<HandCategoryKey>([
  'full_house',
  'four_of_a_kind',
  'straight_flush',
  'royal_flush',
])

/**
 * Strictly map a backend category key or hand rank label (zh/en) to a HandCategoryKey.
 * Uses exact normalized lookup only — never substring `.includes()` matching.
 */
export function resolveHandCategory(raw: string | null | undefined): HandCategoryKey | null {
  if (!raw) return null
  const normalized = raw.trim().toLowerCase()
  return EXACT_HAND_LABEL_MAP[normalized] ?? null
}

export function isFullHouseOrHigherCategory(category: HandCategoryKey | null): boolean {
  return category !== null && FULL_HOUSE_OR_HIGHER.has(category)
}

interface ParsedCard {
  raw: string
  rank: number
  suit: string
  suitOrder: number
}

function parseCardCode(code: string | null): ParsedCard | null {
  if (!code || code.length !== 2) return null
  const rank = RANK_MAP[code[0].toUpperCase()]
  const suit = code[1].toUpperCase()
  const suitOrder = SUIT_ORDER[suit]
  if (!rank || !suitOrder) return null
  return { raw: code, rank, suit, suitOrder }
}

/**
 * Evaluate and sort a 5-card Caribbean Stud poker hand.
 * If any card is face-down (null) or hand length != 5, preserves original order.
 */
export function analyzeHand(cards: readonly (string | null)[]): AnalyzedHand {
  const original = [...cards]
  if (cards.length !== 5) {
    return {
      sortedCards: original,
      category: null,
      labelZh: null,
      isAKHigh: false,
      isQualified: false,
      keyCards: new Set(),
      foldGuard: 'none',
    }
  }

  const parsed: ParsedCard[] = []
  for (const c of cards) {
    const p = parseCardCode(c)
    if (!p) {
      return {
        sortedCards: original,
        category: null,
        labelZh: null,
        isAKHigh: false,
        isQualified: false,
        keyCards: new Set(),
        foldGuard: 'none',
      }
    }
    parsed.push(p)
  }

  const isFlush = parsed.every((p) => p.suit === parsed[0].suit)

  const rankCounts = new Map<number, number>()
  for (const p of parsed) {
    rankCounts.set(p.rank, (rankCounts.get(p.rank) ?? 0) + 1)
  }

  const uniqueRanksDesc = Array.from(rankCounts.keys()).sort((a, b) => b - a)
  let isStraight = false
  let isWheel = false
  let straightHigh = 0

  if (uniqueRanksDesc.length === 5) {
    if (uniqueRanksDesc[0] - uniqueRanksDesc[4] === 4) {
      isStraight = true
      straightHigh = uniqueRanksDesc[0]
    } else if (
      uniqueRanksDesc[0] === 14 &&
      uniqueRanksDesc[1] === 5 &&
      uniqueRanksDesc[2] === 4 &&
      uniqueRanksDesc[3] === 3 &&
      uniqueRanksDesc[4] === 2
    ) {
      isStraight = true
      isWheel = true
      straightHigh = 5
    }
  }

  const countsPattern = Array.from(rankCounts.values()).sort((a, b) => b - a).join(',')

  let category: HandCategoryKey
  if (isStraight && isFlush) {
    category = straightHigh === 14 ? 'royal_flush' : 'straight_flush'
  } else if (countsPattern === '4,1') {
    category = 'four_of_a_kind'
  } else if (countsPattern === '3,2') {
    category = 'full_house'
  } else if (isFlush) {
    category = 'flush'
  } else if (isStraight) {
    category = 'straight'
  } else if (countsPattern === '3,1,1') {
    category = 'three_of_a_kind'
  } else if (countsPattern === '2,2,1') {
    category = 'two_pair'
  } else if (countsPattern === '2,1,1,1') {
    category = 'one_pair'
  } else {
    category = 'high_card'
  }

  // Sort cards according to hand structure
  const sortedParsed = [...parsed].sort((a, b) => {
    if (isStraight) {
      const rankA = isWheel && a.rank === 14 ? 1 : a.rank
      const rankB = isWheel && b.rank === 14 ? 1 : b.rank
      if (rankB !== rankA) return rankB - rankA
      return b.suitOrder - a.suitOrder
    }
    const countA = rankCounts.get(a.rank) ?? 1
    const countB = rankCounts.get(b.rank) ?? 1
    if (countB !== countA) return countB - countA
    if (b.rank !== a.rank) return b.rank - a.rank
    return b.suitOrder - a.suitOrder
  })

  const isAKHigh =
    category === 'high_card' &&
    uniqueRanksDesc.length >= 2 &&
    uniqueRanksDesc[0] === 14 &&
    uniqueRanksDesc[1] === 13

  const isQualified = category !== 'high_card' || isAKHigh

  // Identify key cards forming the hand
  const keyCards = new Set<string>()
  if (
    category === 'royal_flush' ||
    category === 'straight_flush' ||
    category === 'full_house' ||
    category === 'flush' ||
    category === 'straight'
  ) {
    for (const p of sortedParsed) keyCards.add(p.raw)
  } else if (
    category === 'four_of_a_kind' ||
    category === 'three_of_a_kind' ||
    category === 'two_pair' ||
    category === 'one_pair'
  ) {
    for (const p of sortedParsed) {
      if ((rankCounts.get(p.rank) ?? 0) >= 2) {
        keyCards.add(p.raw)
      }
    }
  } else if (isAKHigh) {
    for (const p of sortedParsed) {
      if (p.rank === 14 || p.rank === 13) {
        keyCards.add(p.raw)
      }
    }
  }

  const labelZh = isAKHigh ? 'A-K 高牌' : CATEGORY_LABELS_ZH[category]
  const foldGuard: FoldGuardLevel =
    category !== 'high_card' ? 'strong' : isAKHigh ? 'ak_high' : 'none'

  return {
    sortedCards: sortedParsed.map((p) => p.raw),
    category,
    labelZh,
    isAKHigh,
    isQualified,
    keyCards,
    foldGuard,
  }
}
