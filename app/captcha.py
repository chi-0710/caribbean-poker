"""
Zero-dependency server-side SVG CAPTCHA generator and single-use challenge store.

Security properties:
- Unambiguous 32-character alphanumeric alphabet (excludes 0/O/1/I/l).
- Answers are never stored in plaintext; stored as per-challenge HMAC-SHA256 digests.
- Single-use burn-on-verify: every verification attempt atomically pops the challenge
  from memory regardless of pass/fail, eliminating brute-force & replay attacks.
- Strict scene binding (`login`, `register`, `guest`, `upgrade_guest`, `admin_login`)
  prevents cross-endpoint token reuse.
- Bounded in-memory storage with expired-entry pruning prevents memory DoS.
"""

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException, status

from app.config import settings

CaptchaScene = Literal["login", "register", "guest", "upgrade_guest", "admin_login"]
CaptchaTheme = Literal["casino", "admin"]

CAPTCHA_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CAPTCHA_LENGTH = 4

_CASINO_TEXT_COLORS = (
    "#fde68a",  # amber-200
    "#6ee7b7",  # emerald-300
    "#7dd3fc",  # sky-300
    "#fcd34d",  # amber-300
    "#f9a8d4",  # pink-300
    "#f8fafc",  # slate-50
)
_ADMIN_TEXT_COLORS = (
    "#fbbf24",  # amber-400
    "#38bdf8",  # sky-400
    "#34d399",  # emerald-400
    "#e2e8f0",  # slate-200
    "#c084fc",  # purple-400
    "#f8fafc",  # slate-50
)
_LINE_COLORS = (
    "rgba(251,191,36,0.34)",
    "rgba(52,211,153,0.30)",
    "rgba(56,189,248,0.28)",
    "rgba(244,114,182,0.26)",
)
_SUIT_MARKS = ("♠", "♥", "♦", "♣")


def _rand_int(low: int, high: int) -> int:
    return low + secrets.randbelow(high - low + 1)


def render_svg_captcha(code: str, *, theme: CaptchaTheme = "casino") -> str:
    """Render a high-contrast distorted SVG image encoded as a safe base64 data URI."""
    width = 148
    height = 48
    bg_start, bg_end, grid_stroke = (
        ("#081714", "#0f172a", "rgba(251,191,36,0.08)")
        if theme == "casino"
        else ("#0f172a", "#1e293b", "rgba(148,163,184,0.10)")
    )
    palette = _CASINO_TEXT_COLORS if theme == "casino" else _ADMIN_TEXT_COLORS

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="图形验证码">',
        "<defs>",
        '<linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">',
        f'<stop offset="0%" stop-color="{bg_start}"/>',
        f'<stop offset="100%" stop-color="{bg_end}"/>',
        "</linearGradient>",
        "</defs>",
        f'<rect width="{width}" height="{height}" rx="10" fill="url(#bg)"/>',
    ]

    # Subtle geometric grid
    for gx in range(14, width, 24):
        parts.append(
            f'<line x1="{gx}" y1="0" x2="{gx + 10}" y2="{height}" stroke="{grid_stroke}" stroke-width="1"/>'
        )
    for gy in range(12, height, 16):
        parts.append(
            f'<line x1="0" y1="{gy}" x2="{width}" y2="{gy}" stroke="{grid_stroke}" stroke-width="1"/>'
        )

    # Faint card-suit watermarks in background
    for _ in range(3):
        suit = secrets.choice(_SUIT_MARKS)
        sx = _rand_int(10, width - 16)
        sy = _rand_int(14, height - 6)
        srot = _rand_int(-35, 35)
        parts.append(
            f'<text x="{sx}" y="{sy}" font-size="13" fill="rgba(251,191,36,0.11)" '
            f'transform="rotate({srot} {sx} {sy})">{suit}</text>'
        )

    # Curved Bezier interference arcs (behind characters)
    for _ in range(3):
        x1 = _rand_int(0, 26)
        y1 = _rand_int(6, height - 6)
        cx1 = _rand_int(35, 75)
        cy1 = _rand_int(0, height)
        cx2 = _rand_int(75, 115)
        cy2 = _rand_int(0, height)
        x2 = _rand_int(width - 26, width)
        y2 = _rand_int(6, height - 6)
        stroke = secrets.choice(_LINE_COLORS)
        sw = 1.2 + secrets.randbelow(8) / 10.0
        parts.append(
            f'<path d="M{x1},{y1} C{cx1},{cy1} {cx2},{cy2} {x2},{y2}" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw:.1f}" stroke-linecap="round"/>'
        )

    # Distorted characters
    step = (width - 28) / max(len(code), 1)
    for idx, ch in enumerate(code):
        cx = int(18 + idx * step + _rand_int(-2, 4))
        cy = _rand_int(31, 36)
        rot = _rand_int(-22, 22)
        skew = _rand_int(-10, 10)
        fsize = _rand_int(25, 29)
        color = secrets.choice(palette)
        parts.append(
            f'<text x="{cx}" y="{cy}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="{fsize}" font-weight="900" fill="{color}" '
            f'stroke="rgba(2,6,23,0.65)" stroke-width="0.9" paint-order="stroke" '
            f'transform="rotate({rot} {cx} {cy}) skewX({skew})">{ch}</text>'
        )

    # Foreground light noise curve + dots
    fx1 = _rand_int(4, 24)
    fy1 = _rand_int(10, height - 10)
    fcx = _rand_int(55, 95)
    fcy = _rand_int(4, height - 4)
    fx2 = _rand_int(width - 24, width - 4)
    fy2 = _rand_int(10, height - 10)
    parts.append(
        f'<path d="M{fx1},{fy1} Q{fcx},{fcy} {fx2},{fy2}" '
        f'fill="none" stroke="rgba(253,224,71,0.28)" stroke-width="1.2" stroke-dasharray="4 3"/>'
    )

    for _ in range(22):
        dx = _rand_int(4, width - 4)
        dy = _rand_int(4, height - 4)
        r = 0.8 + secrets.randbelow(10) / 10.0
        col = secrets.choice(palette)
        parts.append(f'<circle cx="{dx}" cy="{dy}" r="{r:.1f}" fill="{col}" opacity="0.32"/>')

    parts.append("</svg>")
    svg_bytes = "".join(parts).encode("utf-8")
    b64 = base64.b64encode(svg_bytes).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


@dataclass(slots=True)
class _CaptchaEntry:
    scene: CaptchaScene
    answer_digest: str
    expires_at: float


class CaptchaChallengeStore:
    """Thread-safe single-use in-memory CAPTCHA challenge store."""

    def __init__(
        self,
        ttl_seconds: int | None = None,
        max_entries: int | None = None,
    ) -> None:
        self._ttl_override = ttl_seconds
        self._max_entries_override = max_entries
        self._entries: dict[str, _CaptchaEntry] = {}
        self._lock = threading.Lock()
        self._ephemeral_salt = secrets.token_bytes(32)

    @property
    def ttl_seconds(self) -> int:
        if self._ttl_override is not None:
            return self._ttl_override
        return max(30, int(settings.AUTH_CAPTCHA_TTL_SECONDS))

    @property
    def max_entries(self) -> int:
        if self._max_entries_override is not None:
            return self._max_entries_override
        return max(100, int(settings.AUTH_CAPTCHA_MAX_ENTRIES))

    def _digest(self, captcha_id: str, scene: str, normalized_code: str) -> str:
        msg = f"{captcha_id}:{scene}:{normalized_code}".encode("utf-8")
        return hmac.new(self._ephemeral_salt, msg, hashlib.sha256).hexdigest()

    def _prune_locked(self, now: float) -> None:
        expired = [cid for cid, entry in self._entries.items() if entry.expires_at <= now]
        for cid in expired:
            self._entries.pop(cid, None)
        overflow = len(self._entries) - self.max_entries
        if overflow > 0:
            # Python 3.7+ dict preserves insertion order -> evict oldest challenges first
            for cid in list(self._entries.keys())[:overflow]:
                self._entries.pop(cid, None)

    def create_challenge(
        self,
        scene: CaptchaScene,
        *,
        theme: CaptchaTheme = "casino",
        now: float | None = None,
    ) -> dict[str, object]:
        ref_now = time.monotonic() if now is None else now
        ttl = self.ttl_seconds
        captcha_id = secrets.token_urlsafe(18)
        code = "".join(secrets.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
        digest = self._digest(captcha_id, scene, code)
        image_data = render_svg_captcha(code, theme=theme)

        with self._lock:
            self._prune_locked(ref_now)
            self._entries[captcha_id] = _CaptchaEntry(
                scene=scene,
                answer_digest=digest,
                expires_at=ref_now + ttl,
            )

        return {
            "captcha_id": captcha_id,
            "image_data": image_data,
            "expires_in": ttl,
            "scene": scene,
            "enabled": settings.AUTH_CAPTCHA_ENABLED,
        }

    def verify_and_consume(
        self,
        captcha_id: str | None,
        captcha_code: str | None,
        *,
        expected_scene: CaptchaScene,
        now: float | None = None,
    ) -> tuple[bool, str]:
        if not settings.AUTH_CAPTCHA_ENABLED:
            return True, ""

        cid = (captcha_id or "").strip()
        raw_code = (captcha_code or "").strip().upper()
        if not cid or not raw_code:
            return False, "请输入图形验证码"

        ref_now = time.monotonic() if now is None else now
        with self._lock:
            # Burn on first check regardless of pass/fail/scene/expiry to block brute-force & replay
            entry = self._entries.pop(cid, None)

        if entry is None:
            return False, "验证码已失效或已使用，请刷新后重试"
        if entry.expires_at <= ref_now:
            return False, "验证码已过期，请刷新后重试"
        if entry.scene != expected_scene:
            return False, "验证码场景不匹配，请刷新后重试"

        expected_digest = self._digest(cid, expected_scene, raw_code)
        if not hmac.compare_digest(entry.answer_digest, expected_digest):
            return False, "验证码错误，请重新输入"

        return True, ""

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


captcha_store = CaptchaChallengeStore()


def verify_captcha_or_raise(
    captcha_id: str | None,
    captcha_code: str | None,
    *,
    scene: CaptchaScene,
) -> None:
    ok, error_message = captcha_store.verify_and_consume(
        captcha_id,
        captcha_code,
        expected_scene=scene,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_message,
        )
