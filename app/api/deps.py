import ipaddress
import math
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.user import User
from app.security import LoginAttemptTracker, decode_access_token
from app.services.bot_service import is_bot_username

bearer_scheme = HTTPBearer(auto_error=False)


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(raw.strip())
    except ValueError:
        return None


def is_trusted_proxy(peer_ip: str, trusted_proxies: list[str] | None = None) -> bool:
    entries = settings.trusted_proxies_list if trusted_proxies is None else trusted_proxies
    if not peer_ip or not entries:
        return False
    if "*" in entries:
        return True
    parsed_peer = _parse_ip(peer_ip)
    if parsed_peer is None:
        return False
    for entry in entries:
        if "/" in entry:
            try:
                if parsed_peer in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        else:
            parsed_entry = _parse_ip(entry)
            if parsed_entry is not None and parsed_peer == parsed_entry:
                return True
    return False


def extract_client_ip(request: Request) -> str:
    """Resolve client IP safely, trusting forwarding headers only from configured proxies."""
    peer_ip = request.client.host if request.client and request.client.host else ""
    if not peer_ip:
        return "unknown"

    if not is_trusted_proxy(peer_ip):
        return peer_ip

    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        valid_ips: list[str] = []
        for part in xff.split(","):
            parsed = _parse_ip(part)
            if parsed is not None:
                valid_ips.append(str(parsed))
        # Walk right-to-left to pick the closest untrusted client IP appended by our reverse proxy.
        for candidate in reversed(valid_ips):
            if not is_trusted_proxy(candidate):
                return candidate
        if valid_ips:
            return valid_ips[0]

    x_real_ip = request.headers.get("x-real-ip", "")
    if x_real_ip:
        parsed_real = _parse_ip(x_real_ip)
        if parsed_real is not None:
            return str(parsed_real)

    return peer_ip


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with periodic stale-bucket pruning."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: int,
        max_keys: int = 10_000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._last_cleanup: float = time.monotonic()
        self._lock = threading.Lock()

    def _cleanup_locked(self, now: float) -> int:
        cutoff = now - self.window_seconds
        stale_keys: list[str] = []
        for key, bucket in self._hits.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                stale_keys.append(key)
        for key in stale_keys:
            self._hits.pop(key, None)

        removed = len(stale_keys)
        if len(self._hits) > self.max_keys:
            overflow = len(self._hits) - self.max_keys
            oldest = sorted(
                self._hits.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for key, _ in oldest:
                self._hits.pop(key, None)
                removed += 1

        self._last_cleanup = now
        return removed

    def cleanup(self, now: float | None = None) -> int:
        ref_now = time.monotonic() if now is None else now
        with self._lock:
            return self._cleanup_locked(ref_now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._last_cleanup = time.monotonic()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if (now - self._last_cleanup) >= self.window_seconds or len(
                self._hits
            ) >= self.max_keys:
                self._cleanup_locked(now)

            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            else:
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(1, math.ceil((bucket[0] + self.window_seconds) - now)) if bucket else 1
                return False, retry_after

            bucket.append(now)
            if len(self._hits) > self.max_keys:
                self._cleanup_locked(now)
            return True, 0

    def check(self, key: str) -> None:
        allowed, retry_after = self.allow(key)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="请求过于频繁，请稍后再试",
                headers={"Retry-After": str(retry_after)},
            )

    def __len__(self) -> int:
        with self._lock:
            return len(self._hits)


auth_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.AUTH_RATE_LIMIT_MAX_REQUESTS,
    window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
)

captcha_rate_limiter = SlidingWindowRateLimiter(
    max_requests=max(60, settings.AUTH_RATE_LIMIT_MAX_REQUESTS * 2),
    window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
)

guest_create_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.GUEST_CREATE_MAX_PER_HOUR,
    window_seconds=settings.GUEST_CREATE_WINDOW_SECONDS,
)


class RoomUnlockAttemptTracker:
    """Per-(user_id, room_id) brute-force tracker for private room password unlocks."""

    def __init__(
        self,
        max_failed_attempts: int,
        lockout_seconds: int,
        max_keys: int = 10_000,
    ) -> None:
        self._tracker = LoginAttemptTracker(
            max_failed_attempts=max_failed_attempts,
            lockout_seconds=lockout_seconds,
            max_keys=max_keys,
        )

    @property
    def max_failed_attempts(self) -> int:
        return self._tracker.max_failed_attempts

    @max_failed_attempts.setter
    def max_failed_attempts(self, value: int) -> None:
        self._tracker.max_failed_attempts = value

    @property
    def lockout_seconds(self) -> int:
        return self._tracker.lockout_seconds

    @lockout_seconds.setter
    def lockout_seconds(self, value: int) -> None:
        self._tracker.lockout_seconds = value

    @staticmethod
    def _make_key(user_id: int, room_id: int) -> str:
        return f"{user_id}:{room_id}"

    def get_lockout_remaining(self, user_id: int, room_id: int) -> int:
        return self._tracker.get_lockout_remaining(self._make_key(user_id, room_id))

    def record_failure(self, user_id: int, room_id: int) -> int:
        return self._tracker.record_failure(self._make_key(user_id, room_id))

    def record_success(self, user_id: int, room_id: int) -> None:
        self._tracker.record_success(self._make_key(user_id, room_id))

    def cleanup(self, now: float | None = None) -> int:
        return self._tracker.cleanup(now=now)

    def reset(self) -> None:
        self._tracker.reset()


room_unlock_attempt_tracker = RoomUnlockAttemptTracker(
    max_failed_attempts=settings.ROOM_UNLOCK_MAX_FAILED_ATTEMPTS,
    lockout_seconds=settings.ROOM_UNLOCK_LOCKOUT_SECONDS,
)


def rate_limit_auth(request: Request) -> None:
    client_ip = extract_client_ip(request)
    auth_rate_limiter.check(client_ip)


def rate_limit_captcha(request: Request) -> None:
    client_ip = extract_client_ip(request)
    captcha_rate_limiter.check(client_ip)


def check_guest_create_rate_limit(request: Request) -> None:
    client_ip = extract_client_ip(request)
    allowed, retry_after = guest_create_rate_limiter.allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="当前网络试玩账号创建过于频繁，请稍后再试，或直接注册正式账号",
            headers={"Retry-After": str(retry_after)},
        )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供有效的登录凭证",
        )
    payload = decode_access_token(credentials.credentials)
    if payload is None or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证无效或已过期",
        )
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证格式错误",
        )
    user = await db.get(User, user_id)
    if user is None or is_bot_username(user.username):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或无访问权限",
        )
    if user.is_banned:
        reason_suffix = f"：{user.banned_reason}" if user.banned_reason else ""
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"账号已被封禁{reason_suffix}",
        )
    token_tv = payload.get("tv", 1)
    if isinstance(token_tv, bool) or not isinstance(token_tv, int) or token_tv != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证已失效，请重新登录",
        )
    return user
