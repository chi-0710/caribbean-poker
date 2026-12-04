"""
Zero-dependency server-side SVG CAPTCHA generator and single-use challenge store.

Security properties:
- Unambiguous 32-character alphanumeric alphabet (excludes 0/O/1/I/l).
- Characters are rendered strictly as randomized quadratic-Bezier vector `<path>` glyphs
  with per-render affine distortion and vertex jitter (zero `<text>` nodes, preventing
  trivial base64/regex extraction without OCR).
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
import math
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

# Normalized multi-stroke vector glyphs on a [0..10] x [0..14] grid for all 32 alphabet chars.
_GlyphStroke = tuple[tuple[float, float], ...]
_GLYPH_STROKES: dict[str, tuple[_GlyphStroke, ...]] = {
    "2": (
        ((1.2, 3.2), (3.0, 0.8), (6.8, 0.8), (8.8, 2.8), (8.6, 5.4), (1.2, 13.2), (9.2, 13.2)),
    ),
    "3": (
        ((1.4, 2.4), (3.4, 0.8), (7.2, 0.8), (8.8, 2.8), (8.2, 5.6), (4.8, 6.8)),
        ((4.8, 6.8), (8.6, 8.0), (9.0, 11.2), (7.0, 13.2), (3.0, 13.2), (1.2, 11.4)),
    ),
    "4": (
        ((7.2, 0.8), (1.2, 9.4), (9.2, 9.4)),
        ((7.2, 0.8), (7.2, 13.2)),
    ),
    "5": (
        ((8.8, 0.8), (2.0, 0.8), (1.6, 6.2), (6.8, 6.2), (9.0, 8.2), (8.8, 11.4), (6.6, 13.2), (2.6, 13.2), (1.2, 11.6)),
    ),
    "6": (
        ((8.4, 2.0), (5.6, 0.8), (2.4, 2.6), (1.4, 7.6), (2.4, 12.0), (5.4, 13.2), (8.4, 11.6), (8.6, 8.4), (5.8, 6.6), (1.6, 7.8)),
    ),
    "7": (
        ((1.2, 0.8), (9.2, 0.8), (3.8, 13.2)),
    ),
    "8": (
        ((5.0, 6.6), (2.2, 5.4), (1.8, 2.8), (3.6, 0.8), (6.4, 0.8), (8.2, 2.8), (7.8, 5.4), (5.0, 6.6)),
        ((5.0, 6.6), (1.8, 8.0), (1.4, 11.0), (3.4, 13.2), (6.6, 13.2), (8.6, 11.0), (8.2, 8.0), (5.0, 6.6)),
    ),
    "9": (
        ((8.4, 6.2), (4.6, 7.4), (1.6, 5.6), (1.6, 2.6), (4.6, 0.8), (7.8, 2.4), (8.6, 6.4), (7.4, 11.4), (4.8, 13.2), (2.0, 12.2)),
    ),
    "A": (
        ((1.0, 13.2), (5.0, 0.8), (9.0, 13.2)),
        ((2.5, 9.2), (7.5, 9.2)),
    ),
    "B": (
        ((1.6, 0.8), (1.6, 13.2)),
        ((1.6, 0.8), (6.4, 0.8), (8.4, 2.4), (8.2, 5.0), (6.2, 6.6), (1.6, 6.6)),
        ((1.6, 6.6), (6.6, 6.6), (8.8, 8.4), (8.6, 11.6), (6.4, 13.2), (1.6, 13.2)),
    ),
    "C": (
        ((8.8, 2.6), (6.6, 0.8), (3.4, 1.0), (1.4, 4.0), (1.4, 10.0), (3.4, 13.0), (6.6, 13.2), (8.8, 11.4)),
    ),
    "D": (
        ((1.6, 0.8), (1.6, 13.2)),
        ((1.6, 0.8), (5.8, 0.8), (8.4, 3.2), (8.8, 7.0), (8.4, 10.8), (5.8, 13.2), (1.6, 13.2)),
    ),
    "E": (
        ((8.6, 0.8), (1.6, 0.8), (1.6, 13.2), (8.6, 13.2)),
        ((1.6, 6.8), (7.4, 6.8)),
    ),
    "F": (
        ((8.6, 0.8), (1.6, 0.8), (1.6, 13.2)),
        ((1.6, 6.8), (7.4, 6.8)),
    ),
    "G": (
        ((8.8, 2.6), (6.6, 0.8), (3.4, 1.0), (1.4, 4.0), (1.4, 10.0), (3.4, 13.0), (6.8, 13.2), (8.8, 11.0), (8.8, 7.4), (5.4, 7.4)),
    ),
    "H": (
        ((1.6, 0.8), (1.6, 13.2)),
        ((8.4, 0.8), (8.4, 13.2)),
        ((1.6, 6.8), (8.4, 6.8)),
    ),
    "J": (
        ((3.4, 0.8), (8.6, 0.8)),
        ((7.4, 0.8), (7.4, 10.4), (6.0, 13.0), (3.4, 13.2), (1.6, 11.2)),
    ),
    "K": (
        ((1.6, 0.8), (1.6, 13.2)),
        ((8.6, 0.8), (1.8, 7.4)),
        ((3.8, 5.8), (8.8, 13.2)),
    ),
    "L": (
        ((1.8, 0.8), (1.8, 13.2), (8.8, 13.2)),
    ),
    "M": (
        ((1.0, 13.2), (1.0, 0.8), (5.0, 8.2), (9.0, 0.8), (9.0, 13.2)),
    ),
    "N": (
        ((1.4, 13.2), (1.4, 0.8), (8.6, 13.2), (8.6, 0.8)),
    ),
    "P": (
        ((1.6, 13.2), (1.6, 0.8), (6.4, 0.8), (8.6, 2.4), (8.6, 5.6), (6.4, 7.4), (1.6, 7.4)),
    ),
    "Q": (
        ((5.0, 0.8), (2.2, 2.0), (1.2, 7.0), (2.2, 12.0), (5.0, 13.2), (7.8, 12.0), (8.8, 7.0), (7.8, 2.0), (5.0, 0.8)),
        ((6.0, 9.6), (9.2, 13.6)),
    ),
    "R": (
        ((1.6, 13.2), (1.6, 0.8), (6.4, 0.8), (8.6, 2.4), (8.6, 5.4), (6.4, 7.2), (1.6, 7.2)),
        ((5.2, 7.2), (8.8, 13.2)),
    ),
    "S": (
        ((8.4, 2.4), (6.4, 0.8), (3.2, 1.0), (1.6, 2.8), (2.2, 5.4), (5.0, 6.8), (7.8, 8.2), (8.6, 10.8), (6.8, 13.0), (3.4, 13.2), (1.4, 11.4)),
    ),
    "T": (
        ((1.0, 0.8), (9.0, 0.8)),
        ((5.0, 0.8), (5.0, 13.2)),
    ),
    "U": (
        ((1.4, 0.8), (1.4, 9.6), (2.8, 12.6), (5.0, 13.2), (7.2, 12.6), (8.6, 9.6), (8.6, 0.8)),
    ),
    "V": (
        ((1.0, 0.8), (5.0, 13.2), (9.0, 0.8)),
    ),
    "W": (
        ((0.8, 0.8), (2.6, 13.2), (5.0, 5.2), (7.4, 13.2), (9.2, 0.8)),
    ),
    "X": (
        ((1.4, 0.8), (8.6, 13.2)),
        ((8.6, 0.8), (1.4, 13.2)),
    ),
    "Y": (
        ((1.2, 0.8), (5.0, 6.8), (8.8, 0.8)),
        ((5.0, 6.8), (5.0, 13.2)),
    ),
    "Z": (
        ((1.4, 0.8), (8.6, 0.8), (1.4, 13.2), (8.6, 13.2)),
    ),
}


def _rand_int(low: int, high: int) -> int:
    return low + secrets.randbelow(high - low + 1)


def _rand_float(low: float, high: float) -> float:
    return low + (secrets.randbelow(10_001) / 10_000.0) * (high - low)


def _stroke_to_bezier_d(points: list[tuple[float, float]]) -> str:
    if not points:
        return ""
    x0, y0 = points[0]
    segs = [f"M{x0:.1f},{y0:.1f}"]
    for idx in range(1, len(points)):
        px, py = points[idx - 1]
        nx, ny = points[idx]
        mx = (px + nx) * 0.5 + _rand_float(-0.55, 0.55)
        my = (py + ny) * 0.5 + _rand_float(-0.55, 0.55)
        segs.append(f"Q{mx:.1f},{my:.1f} {nx:.1f},{ny:.1f}")
    return " ".join(segs)


def _build_glyph_path_elements(
    ch: str,
    *,
    cx: float,
    cy: float,
    color: str,
) -> list[str]:
    strokes = _GLYPH_STROKES.get(ch.upper(), ())
    if not strokes:
        return []
    sx = _rand_float(1.95, 2.30)
    sy = _rand_float(1.80, 2.10)
    angle = math.radians(_rand_float(-18.0, 18.0))
    cos_r = math.cos(angle)
    sin_r = math.sin(angle)
    shear = _rand_float(-0.18, 0.18)
    stroke_w = _rand_float(3.0, 3.5)

    elements: list[str] = []
    for stroke in strokes:
        transformed: list[tuple[float, float]] = []
        for px, py in stroke:
            lx = (px - 5.0) * sx
            ly = (py - 7.0) * sy
            lx = lx + ly * shear
            rx = lx * cos_r - ly * sin_r + cx + _rand_float(-0.50, 0.50)
            ry = lx * sin_r + ly * cos_r + cy + _rand_float(-0.50, 0.50)
            transformed.append((rx, ry))
        d = _stroke_to_bezier_d(transformed)
        # Outer dark shadow + inner high-contrast glyph stroke (zero <text> elements)
        elements.append(
            f'<path d="{d}" fill="none" stroke="rgba(2,6,23,0.72)" '
            f'stroke-width="{stroke_w + 1.9:.1f}" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="{d}" fill="none" stroke="{color}" '
            f'stroke-width="{stroke_w:.1f}" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    return elements


def render_svg_captcha(code: str, *, theme: CaptchaTheme = "casino") -> str:
    """Render a high-contrast distorted vector-path SVG image encoded as a safe base64 data URI."""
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

    # Faint geometric diamond watermarks in background (pure paths, no <text>)
    for _ in range(3):
        dx = _rand_int(14, width - 14)
        dy = _rand_int(10, height - 10)
        dr = _rand_int(4, 7)
        parts.append(
            f'<path d="M{dx},{dy - dr} L{dx + dr},{dy} L{dx},{dy + dr} L{dx - dr},{dy} Z" '
            f'fill="rgba(251,191,36,0.10)"/>'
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

    # Distorted vector-path characters (no plaintext <text> nodes)
    char_count = max(len(code), 1)
    step = (width - 24) / char_count
    glyph_elements: list[str] = []
    for idx, ch in enumerate(code):
        cx = 12.0 + (idx + 0.5) * step + _rand_float(-2.0, 2.0)
        cy = _rand_float(22.5, 25.5)
        color = secrets.choice(palette)
        glyph_elements.extend(_build_glyph_path_elements(ch, cx=cx, cy=cy, color=color))

    # Shuffle stroke emission order so path index does not reveal character order
    for i in range(len(glyph_elements) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        glyph_elements[i], glyph_elements[j] = glyph_elements[j], glyph_elements[i]
    parts.extend(glyph_elements)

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
