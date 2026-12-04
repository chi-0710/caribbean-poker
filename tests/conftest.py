import os
import sys

# Ensure isolated pytest runs succeed even when the workspace .env has DEBUG=false
# without an ADMIN_JWT_SECRET_KEY configured yet (never mutating production .env).
os.environ.setdefault(
    "ADMIN_JWT_SECRET_KEY",
    "pytest-isolated-admin-jwt-secret-key-minimum-32-chars-2026",
)

import pytest
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.api.admin_deps import admin_auth_rate_limiter, admin_captcha_rate_limiter
from app.api.deps import (
    auth_rate_limiter,
    captcha_rate_limiter,
    guest_create_rate_limiter,
    room_unlock_attempt_tracker,
)
from app.captcha import captcha_store
from app.config import settings
from app.database import build_engine as _real_build_engine
from app.security import (
    admin_login_attempt_tracker,
    admin_token_revocation_store,
    login_attempt_tracker,
    token_revocation_store,
)
from app.services.admin_service import reset_table_inspect_audit_cache


# Allow pure-MySQL BigInteger primary keys to run against isolated tmp SQLite DBs in tests,
# without touching app/models or the live MySQL database.
@compiles(BigInteger, "sqlite")
def _compile_bigint_for_sqlite(element, compiler, **kw):
    return "INTEGER"


def _test_build_engine(database_url: str):
    if database_url.startswith("sqlite"):
        return create_async_engine(
            database_url,
            echo=False,
            connect_args={"check_same_thread": False},
        )
    return _real_build_engine(database_url)


@pytest.fixture(autouse=True)
def _isolate_test_state(monkeypatch: pytest.MonkeyPatch):
    # Support legacy test modules that call build_engine("sqlite+aiosqlite:///...")
    # while keeping app.database.build_engine strictly MySQL-only.
    for mod_name in (
        "test_api_and_7player",
        "test_regressions",
        "tests.test_api_and_7player",
        "tests.test_regressions",
    ):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "build_engine"):
            monkeypatch.setattr(mod, "build_engine", _test_build_engine)

    # Disable CAPTCHA by default for legacy domain tests; tests/test_captcha.py explicitly enables it.
    monkeypatch.setattr(settings, "AUTH_CAPTCHA_ENABLED", False)
    auth_rate_limiter.reset()
    captcha_rate_limiter.reset()
    guest_create_rate_limiter.reset()
    admin_auth_rate_limiter.reset()
    admin_captcha_rate_limiter.reset()
    room_unlock_attempt_tracker.reset()
    login_attempt_tracker.reset()
    token_revocation_store.reset()
    admin_login_attempt_tracker.reset()
    admin_token_revocation_store.reset()
    captcha_store.reset()
    reset_table_inspect_audit_cache()
    yield
    auth_rate_limiter.reset()
    captcha_rate_limiter.reset()
    guest_create_rate_limiter.reset()
    admin_auth_rate_limiter.reset()
    admin_captcha_rate_limiter.reset()
    room_unlock_attempt_tracker.reset()
    login_attempt_tracker.reset()
    token_revocation_store.reset()
    admin_login_attempt_tracker.reset()
    admin_token_revocation_store.reset()
    captcha_store.reset()
    reset_table_inspect_audit_cache()
