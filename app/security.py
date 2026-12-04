import math
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.config import settings

ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"
ROOM_ACCESS_TOKEN_TYPE = "room_access"
ADMIN_ACCESS_TOKEN_TYPE = "admin_access"
ADMIN_JWT_AUDIENCE = "admin"


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8"),
        )
    except ValueError:
        return False


_DUMMY_PASSWORD_HASH: str = hash_password("dummy-timing-guard-placeholder-0000")


def verify_dummy_password(plain_password: str) -> None:
    """Perform a constant-work bcrypt check when a username does not exist."""
    verify_password(plain_password, _DUMMY_PASSWORD_HASH)


class TokenRevocationStore:
    """In-memory JWT revocation blacklist keyed by jti with expiry pruning."""

    def __init__(self, max_entries: int = 100_000, cleanup_interval: float = 60.0) -> None:
        self._max_entries = max_entries
        self._cleanup_interval = cleanup_interval
        self._revoked: dict[str, float] = {}
        self._last_cleanup: float = time.time()
        self._lock = threading.Lock()

    def _cleanup_locked(self, now: float) -> int:
        expired = [jti for jti, exp in self._revoked.items() if exp <= now]
        for jti in expired:
            self._revoked.pop(jti, None)
        self._last_cleanup = now
        if len(self._revoked) > self._max_entries:
            overflow = len(self._revoked) - self._max_entries
            oldest = sorted(self._revoked.items(), key=lambda item: item[1])[:overflow]
            for jti, _ in oldest:
                self._revoked.pop(jti, None)
        return len(expired)

    def cleanup(self, now: float | None = None) -> int:
        ref_now = time.time() if now is None else now
        with self._lock:
            return self._cleanup_locked(ref_now)

    def revoke(self, jti: str, exp: float) -> None:
        if not jti:
            return
        now = time.time()
        if exp <= now:
            return
        with self._lock:
            if (now - self._last_cleanup) >= self._cleanup_interval or len(
                self._revoked
            ) >= self._max_entries:
                self._cleanup_locked(now)
            self._revoked[jti] = exp
            if len(self._revoked) > self._max_entries:
                self._cleanup_locked(now)

    def is_revoked(self, jti: str) -> bool:
        if not jti:
            return True
        now = time.time()
        with self._lock:
            exp = self._revoked.get(jti)
            if exp is None:
                return False
            if exp <= now:
                self._revoked.pop(jti, None)
                return False
            return True

    def reset(self) -> None:
        with self._lock:
            self._revoked.clear()
            self._last_cleanup = time.time()

    def __len__(self) -> int:
        with self._lock:
            return len(self._revoked)


class LoginAttemptTracker:
    """Account-level login failure tracker with temporary lockout and stale-entry cleanup."""

    def __init__(
        self,
        max_failed_attempts: int,
        lockout_seconds: int,
        max_keys: int = 10_000,
    ) -> None:
        self.max_failed_attempts = max_failed_attempts
        self.lockout_seconds = lockout_seconds
        self.max_keys = max_keys
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._last_cleanup: float = time.monotonic()
        self._lock = threading.Lock()

    @staticmethod
    def _normalize_key(username: str) -> str:
        return username.strip().lower()

    def _cleanup_locked(self, now: float) -> int:
        removed = 0
        cutoff = now - self.lockout_seconds

        expired_locks = [k for k, until in self._locked_until.items() if until <= now]
        for k in expired_locks:
            self._locked_until.pop(k, None)
            removed += 1

        stale_buckets: list[str] = []
        for k, bucket in self._failures.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                stale_buckets.append(k)
        for k in stale_buckets:
            self._failures.pop(k, None)
            removed += 1

        if len(self._failures) > self.max_keys:
            overflow = len(self._failures) - self.max_keys
            oldest = sorted(
                self._failures.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for k, _ in oldest:
                self._failures.pop(k, None)
                removed += 1

        if len(self._locked_until) > self.max_keys:
            overflow = len(self._locked_until) - self.max_keys
            oldest_locks = sorted(self._locked_until.items(), key=lambda item: item[1])[:overflow]
            for k, _ in oldest_locks:
                self._locked_until.pop(k, None)
                removed += 1

        self._last_cleanup = now
        return removed

    def cleanup(self, now: float | None = None) -> int:
        ref_now = time.monotonic() if now is None else now
        with self._lock:
            return self._cleanup_locked(ref_now)

    def get_lockout_remaining(self, username: str) -> int:
        key = self._normalize_key(username)
        if not key:
            return 0
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until is None:
                return 0
            if until <= now:
                self._locked_until.pop(key, None)
                return 0
            return max(1, math.ceil(until - now))

    def record_failure(self, username: str) -> int:
        key = self._normalize_key(username)
        if not key:
            return 0
        now = time.monotonic()
        cutoff = now - self.lockout_seconds
        with self._lock:
            if (now - self._last_cleanup) >= self.lockout_seconds or len(
                self._failures
            ) >= self.max_keys:
                self._cleanup_locked(now)

            bucket = self._failures.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            bucket.append(now)

            if len(bucket) >= self.max_failed_attempts:
                self._failures.pop(key, None)
                until = now + self.lockout_seconds
                self._locked_until[key] = until
                if len(self._locked_until) > self.max_keys:
                    self._cleanup_locked(now)
                return max(1, math.ceil(until - now))
            if len(self._failures) > self.max_keys:
                self._cleanup_locked(now)
            return 0

    def record_success(self, username: str) -> None:
        key = self._normalize_key(username)
        if not key:
            return
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()
            self._last_cleanup = time.monotonic()


token_revocation_store = TokenRevocationStore()
login_attempt_tracker = LoginAttemptTracker(
    max_failed_attempts=settings.LOGIN_MAX_FAILED_ATTEMPTS,
    lockout_seconds=settings.LOGIN_LOCKOUT_SECONDS,
)
admin_token_revocation_store = TokenRevocationStore()
admin_login_attempt_tracker = LoginAttemptTracker(
    max_failed_attempts=settings.LOGIN_MAX_FAILED_ATTEMPTS,
    lockout_seconds=settings.LOGIN_LOCKOUT_SECONDS,
)


def create_access_token(user_id: int, username: str, token_version: int = 1) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    now_ts = int(now.timestamp())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "tv": int(token_version),
        "iss": settings.JWT_ISSUER,
        "jti": uuid.uuid4().hex,
        "type": ACCESS_TOKEN_TYPE,
        "iat": now_ts,
        "nbf": now_ts,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any] | None:
    if not token or not isinstance(token, str):
        return None
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=settings.JWT_ISSUER,
            options={"require": ["sub", "exp", "iat", "iss", "jti", "type"]},
        )
    except jwt.PyJWTError:
        return None

    if payload.get("type") != ACCESS_TOKEN_TYPE:
        return None
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        return None
    if token_revocation_store.is_revoked(jti):
        return None
    if "tv" not in payload:
        payload["tv"] = 1
    else:
        raw_tv = payload.get("tv")
        if isinstance(raw_tv, bool) or not isinstance(raw_tv, int) or raw_tv < 1:
            return None
    return payload


def revoke_access_token(token: str) -> bool:
    payload = decode_access_token(token)
    if payload is None:
        return False
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not isinstance(jti, str) or not isinstance(exp, (int, float)):
        return False
    token_revocation_store.revoke(jti, float(exp))
    return True


def create_admin_access_token(
    admin_id: int,
    username: str,
    role: str = "superadmin",
    token_version: int = 1,
) -> str:
    secret = settings.ADMIN_JWT_SECRET_KEY.strip()
    if not secret:
        raise RuntimeError("ADMIN_JWT_SECRET_KEY is not configured")
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.ADMIN_TOKEN_EXPIRE_MINUTES)
    now_ts = int(now.timestamp())
    payload: dict[str, Any] = {
        "sub": str(admin_id),
        "username": username,
        "role": role,
        "tv": int(token_version),
        "iss": settings.JWT_ISSUER,
        "aud": ADMIN_JWT_AUDIENCE,
        "jti": uuid.uuid4().hex,
        "type": ADMIN_ACCESS_TOKEN_TYPE,
        "iat": now_ts,
        "nbf": now_ts,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_admin_access_token(token: str) -> dict[str, Any] | None:
    secret = settings.ADMIN_JWT_SECRET_KEY.strip()
    if not token or not isinstance(token, str) or not secret:
        return None
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            issuer=settings.JWT_ISSUER,
            audience=ADMIN_JWT_AUDIENCE,
            options={
                "require": [
                    "sub",
                    "exp",
                    "iat",
                    "nbf",
                    "iss",
                    "aud",
                    "jti",
                    "type",
                    "tv",
                ]
            },
        )
    except jwt.PyJWTError:
        return None

    if payload.get("type") != ADMIN_ACCESS_TOKEN_TYPE:
        return None
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        return None
    if admin_token_revocation_store.is_revoked(jti):
        return None
    raw_tv = payload.get("tv")
    if isinstance(raw_tv, bool) or not isinstance(raw_tv, int) or raw_tv < 1:
        return None
    return payload


def revoke_admin_access_token(token: str) -> bool:
    payload = decode_admin_access_token(token)
    if payload is None:
        return False
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not isinstance(jti, str) or not isinstance(exp, (int, float)):
        return False
    admin_token_revocation_store.revoke(jti, float(exp))
    return True


def create_room_access_token(user_id: int, room_id: int, password_version: int) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.ROOM_ACCESS_TOKEN_EXPIRE_MINUTES)
    now_ts = int(now.timestamp())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "room_id": int(room_id),
        "pw_ver": int(password_version),
        "iss": settings.JWT_ISSUER,
        "jti": uuid.uuid4().hex,
        "type": ROOM_ACCESS_TOKEN_TYPE,
        "iat": now_ts,
        "nbf": now_ts,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_room_access_token(
    token: str,
    expected_user_id: int,
    expected_room_id: int,
    expected_password_version: int,
) -> dict[str, Any] | None:
    if not token or not isinstance(token, str):
        return None
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=settings.JWT_ISSUER,
            options={
                "require": [
                    "sub",
                    "room_id",
                    "pw_ver",
                    "exp",
                    "iat",
                    "nbf",
                    "iss",
                    "jti",
                    "type",
                ]
            },
        )
    except jwt.PyJWTError:
        return None

    if payload.get("type") != ROOM_ACCESS_TOKEN_TYPE:
        return None
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        return None
    if token_revocation_store.is_revoked(jti):
        return None

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str) or raw_sub != str(expected_user_id):
        return None

    raw_room_id = payload.get("room_id")
    if isinstance(raw_room_id, bool) or not isinstance(raw_room_id, int):
        return None
    if raw_room_id != expected_room_id:
        return None

    raw_pw_ver = payload.get("pw_ver")
    if isinstance(raw_pw_ver, bool) or not isinstance(raw_pw_ver, int):
        return None
    if raw_pw_ver != expected_password_version:
        return None

    return payload
