// Zero-dependency Web Audio API synthesizer for table feedback sounds
const MUTE_STORAGE_KEY = 'caribbean_poker_muted'
const VOLUME_STORAGE_KEY = 'caribbean_poker_volume'
const MAX_PLAYED_KEYS = 240

function clampVolume(value: number): number {
  if (!Number.isFinite(value)) return 0.75
  return Math.max(0, Math.min(1, Math.round(value * 100) / 100))
}

function loadInitialVolume(): number {
  if (typeof localStorage === 'undefined') return 0.75
  const raw = localStorage.getItem(VOLUME_STORAGE_KEY)
  if (raw === null) return 0.75
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? clampVolume(parsed) : 0.75
}

class SoundEngine {
  private ctx: AudioContext | null = null
  private masterGain: GainNode | null = null
  private muted: boolean =
    typeof localStorage !== 'undefined' && localStorage.getItem(MUTE_STORAGE_KEY) === 'true'
  private volume: number = loadInitialVolume()
  private lastPlayedAt = new Map<string, number>()
  private playedKeys = new Map<string, number>()

  isMuted(): boolean {
    return this.muted || this.volume <= 0
  }

  getVolume(): number {
    return this.volume
  }

  private syncMasterGain() {
    if (!this.ctx || !this.masterGain) return
    const target = this.muted ? 0 : this.volume
    this.masterGain.gain.setValueAtTime(target, this.ctx.currentTime)
  }

  setVolume(nextVolume: number, options: { preview?: boolean } = {}): number {
    const clamped = clampVolume(nextVolume)
    this.volume = clamped
    if (clamped <= 0) {
      this.muted = true
    } else if (this.muted) {
      this.muted = false
    }
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(VOLUME_STORAGE_KEY, String(this.volume))
      localStorage.setItem(MUTE_STORAGE_KEY, String(this.muted))
    }
    this.syncMasterGain()
    if (options.preview && !this.muted && this.volume > 0) {
      this.playVolumePreview()
    }
    return this.volume
  }

  toggleMute(): boolean {
    if (this.isMuted()) {
      this.muted = false
      if (this.volume <= 0) {
        this.volume = 0.5
        if (typeof localStorage !== 'undefined') {
          localStorage.setItem(VOLUME_STORAGE_KEY, String(this.volume))
        }
      }
    } else {
      this.muted = true
    }
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(MUTE_STORAGE_KEY, String(this.muted))
    }
    this.syncMasterGain()
    return this.isMuted()
  }

  /** Clear dedup history (useful on room switch or tests). */
  resetDeduplication() {
    this.lastPlayedAt.clear()
    this.playedKeys.clear()
  }

  private nowMs(): number {
    return typeof performance !== 'undefined' ? performance.now() : Date.now()
  }

  /**
   * Prevent audio stacking and duplicate playback:
   * - If `dedupKey` was already played, suppress replay.
   * - If the same `channel` played within `cooldownMs`, suppress replay.
   */
  private shouldPlay(channel: string, cooldownMs: number, dedupKey?: string): boolean {
    if (this.isMuted()) return false
    const now = this.nowMs()
    if (dedupKey) {
      if (this.playedKeys.has(dedupKey)) {
        return false
      }
    }
    const prev = this.lastPlayedAt.get(channel)
    if (prev !== undefined && now - prev < cooldownMs) {
      return false
    }
    this.lastPlayedAt.set(channel, now)
    if (dedupKey) {
      this.playedKeys.set(dedupKey, now)
      if (this.playedKeys.size > MAX_PLAYED_KEYS) {
        const oldestKey = this.playedKeys.keys().next().value
        if (oldestKey !== undefined) {
          this.playedKeys.delete(oldestKey)
        }
      }
    }
    return true
  }

  private getAudioOutput(): { ctx: AudioContext; out: GainNode } | null {
    if (this.isMuted() || typeof window === 'undefined') return null
    if (!this.ctx) {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      if (AudioCtx) {
        this.ctx = new AudioCtx()
        this.masterGain = this.ctx.createGain()
        this.masterGain.gain.setValueAtTime(this.muted ? 0 : this.volume, this.ctx.currentTime)
        this.masterGain.connect(this.ctx.destination)
      }
    }
    if (!this.ctx || !this.masterGain) return null
    if (this.ctx.state === 'suspended') {
      this.ctx.resume().catch(() => {})
    }
    this.syncMasterGain()
    return { ctx: this.ctx, out: this.masterGain }
  }

  private tone(
    freq: number,
    duration: number,
    type: OscillatorType = 'sine',
    gainVal = 0.08,
    delay = 0
  ) {
    const audio = this.getAudioOutput()
    if (!audio) return
    const { ctx, out } = audio
    const now = ctx.currentTime + delay
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.type = type
    osc.frequency.setValueAtTime(freq, now)
    gain.gain.setValueAtTime(gainVal, now)
    gain.gain.exponentialRampToValueAtTime(0.001, now + duration)
    osc.connect(gain)
    gain.connect(out)
    osc.start(now)
    osc.stop(now + duration)
  }

  /** Short filtered noise burst, sounds like a card snapping onto felt. */
  private snap(delay = 0, gainVal = 0.12) {
    const audio = this.getAudioOutput()
    if (!audio) return
    const { ctx, out } = audio
    const now = ctx.currentTime + delay
    const len = Math.floor(ctx.sampleRate * 0.06)
    const buffer = ctx.createBuffer(1, len, ctx.sampleRate)
    const data = buffer.getChannelData(0)
    for (let i = 0; i < len; i++) {
      data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 3)
    }
    const src = ctx.createBufferSource()
    src.buffer = buffer
    const filter = ctx.createBiquadFilter()
    filter.type = 'bandpass'
    filter.frequency.value = 2400
    filter.Q.value = 0.9
    const gain = ctx.createGain()
    gain.gain.setValueAtTime(gainVal, now)
    src.connect(filter)
    filter.connect(gain)
    gain.connect(out)
    src.start(now)
  }

  playVolumePreview() {
    if (!this.shouldPlay('preview', 160)) return
    this.tone(1100, 0.055, 'triangle', 0.08, 0)
  }

  playChip(dedupKey?: string) {
    if (!this.shouldPlay('chip', 80, dedupKey)) return
    this.tone(1400, 0.06, 'triangle', 0.09, 0)
    this.tone(2100, 0.05, 'sine', 0.06, 0.03)
    this.tone(1750, 0.05, 'triangle', 0.05, 0.08)
  }

  playDeal(dedupKey?: string) {
    if (!this.shouldPlay('deal', 260, dedupKey)) return
    for (let i = 0; i < 5; i++) this.snap(i * 0.09, 0.1)
  }

  playWin(dedupKey?: string) {
    if (!this.shouldPlay('win', 300, dedupKey)) return
    this.tone(523.25, 0.14, 'triangle', 0.1, 0)
    this.tone(659.25, 0.14, 'triangle', 0.1, 0.1)
    this.tone(783.99, 0.18, 'triangle', 0.11, 0.2)
    this.tone(1046.5, 0.32, 'triangle', 0.1, 0.32)
    for (let i = 0; i < 6; i++) this.tone(1800 + i * 160, 0.05, 'sine', 0.03, 0.45 + i * 0.06)
  }

  playLose(dedupKey?: string) {
    if (!this.shouldPlay('lose', 300, dedupKey)) return
    this.tone(330, 0.15, 'sine', 0.07, 0)
    this.tone(247, 0.22, 'sine', 0.07, 0.12)
  }

  playFlip(dedupKey?: string) {
    if (!this.shouldPlay('flip', 240, dedupKey)) return
    for (let i = 0; i < 5; i++) this.snap(i * 0.13, 0.07)
    this.tone(880, 0.07, 'sine', 0.04, 0.6)
  }

  /** Single crisp card snap for staggered dealer/player reveal. */
  playCardFlip(isLast = false, dedupKey?: string) {
    if (!this.shouldPlay('card_flip', 70, dedupKey)) return
    this.snap(0, isLast ? 0.14 : 0.09)
    if (isLast) {
      this.tone(920, 0.09, 'triangle', 0.06, 0.03)
    } else {
      this.tone(660, 0.05, 'sine', 0.03, 0.02)
    }
  }

  /** Soft double heartbeat pulse during 5th-card suspense reveal. */
  playSuspenseTick(dedupKey?: string) {
    if (!this.shouldPlay('suspense', 250, dedupKey)) return
    this.tone(110, 0.11, 'sine', 0.09, 0)
    this.tone(92, 0.14, 'sine', 0.07, 0.16)
  }

  /**
   * Urgent final 5-second countdown cue for active betting / action decisions.
   * Escalates pitch from 5s down to 1s with a double-pulse alert on the last 2 seconds.
   */
  playCountdownTick(secondsLeft: number, dedupKey?: string) {
    const sec = Math.floor(secondsLeft)
    if (sec < 1 || sec > 5) return
    if (!this.shouldPlay('countdown', 650, dedupKey)) return
    const pitchMap: Record<number, number> = {
      5: 720,
      4: 800,
      3: 890,
      2: 1020,
      1: 1180,
    }
    const freq = pitchMap[sec] ?? 880
    if (sec <= 2) {
      this.tone(freq, 0.085, 'triangle', 0.1, 0)
      this.tone(freq * 1.15, 0.095, 'triangle', 0.09, 0.095)
      this.tone(140, 0.09, 'sine', 0.07, 0)
    } else {
      this.tone(freq, 0.075, 'triangle', 0.085, 0)
      this.tone(130, 0.06, 'sine', 0.045, 0)
    }
  }

  /** Dealer qualification verdict sound: bright chime if qualified, soft descending tone if not. */
  playQualify(qualified: boolean, dedupKey?: string) {
    if (!this.shouldPlay('qualify', 260, dedupKey)) return
    if (qualified) {
      this.tone(587.33, 0.12, 'triangle', 0.08, 0)
      this.tone(880, 0.22, 'triangle', 0.09, 0.09)
    } else {
      this.tone(440, 0.14, 'sine', 0.07, 0)
      this.tone(329.63, 0.22, 'sine', 0.07, 0.11)
    }
  }

  /** Chips swept from folded/losing seats into the dealer's pool. */
  playCollectChips(dedupKey?: string) {
    if (!this.shouldPlay('collect', 150, dedupKey)) return
    this.tone(1280, 0.05, 'triangle', 0.07, 0)
    this.tone(1520, 0.05, 'triangle', 0.06, 0.055)
    this.tone(1760, 0.06, 'sine', 0.05, 0.11)
  }

  /** Tiered payout sound when paying a winning seat. */
  playPayout(tier: 'normal' | 'medium' | 'mega' = 'normal', dedupKey?: string) {
    if (!this.shouldPlay('payout', 240, dedupKey)) return
    if (tier === 'mega') {
      const notes = [523.25, 659.25, 783.99, 1046.5, 1318.5, 1567.98]
      notes.forEach((f, idx) => this.tone(f, 0.22, 'triangle', 0.11, idx * 0.075))
      for (let i = 0; i < 8; i++) {
        this.tone(1900 + i * 140, 0.06, 'sine', 0.035, 0.35 + i * 0.05)
      }
      return
    }
    if (tier === 'medium') {
      this.tone(587.33, 0.12, 'triangle', 0.09, 0)
      this.tone(739.99, 0.12, 'triangle', 0.09, 0.08)
      this.tone(880, 0.2, 'triangle', 0.1, 0.16)
      this.tone(1850, 0.05, 'sine', 0.04, 0.24)
      this.tone(2150, 0.05, 'sine', 0.04, 0.3)
      return
    }
    this.tone(1500, 0.06, 'triangle', 0.08, 0)
    this.tone(2050, 0.07, 'sine', 0.06, 0.05)
  }

  /** Distinct alert when a per-hand cap or dealer bankroll cap is hit. */
  playCapAlert(reason: 'hand_limit' | 'bankroll', dedupKey?: string) {
    if (!this.shouldPlay('cap', 260, dedupKey)) return
    if (reason === 'bankroll') {
      this.tone(220, 0.16, 'sawtooth', 0.06, 0)
      this.tone(196, 0.24, 'sawtooth', 0.06, 0.14)
    } else {
      this.tone(783.99, 0.1, 'triangle', 0.07, 0)
      this.tone(1046.5, 0.14, 'triangle', 0.07, 0.09)
    }
  }
}

export const soundEngine = new SoundEngine()
