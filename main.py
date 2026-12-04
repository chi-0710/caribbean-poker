import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import database
from app.api.auth import router as auth_router
from app.api.deps import is_trusted_proxy
from app.api.history import router as history_router
from app.api.rooms import router as rooms_router
from app.config import settings
from app.game.room_manager import room_manager
from app.services.admin_service import ensure_bootstrap_admin
from app.services.ledger_service import reconcile_unfinished_rounds
from app.services.lobby_service import ensure_default_rooms
from app.ws.table_ws import router as ws_router


class SecurityHeadersMiddleware:
    """Pure ASGI middleware injecting baseline HTTP security headers."""

    _STATIC_HEADERS: tuple[tuple[str, str], ...] = (
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
        ("X-Permitted-Cross-Domain-Policies", "none"),
        ("Cross-Origin-Opener-Policy", "same-origin"),
        ("Cross-Origin-Resource-Policy", "same-site"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        scheme = scope.get("scheme", "http")
        client = scope.get("client")
        peer_ip = client[0] if client else ""
        req_headers = {k.lower(): v for k, v in scope.get("headers", [])}
        forwarded_proto = req_headers.get(b"x-forwarded-proto", b"").decode("latin-1").strip().lower()
        is_https = scheme == "https" or (
            forwarded_proto == "https" and is_trusted_proxy(peer_ip)
        )

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for header_name, header_value in self._STATIC_HEADERS:
                    headers.setdefault(header_name, header_value)
                if path.startswith("/api/") or path.startswith("/v2/admin/api/"):
                    headers.setdefault("Cache-Control", "no-store")
                if is_https:
                    headers.setdefault(
                        "Strict-Transport-Security",
                        "max-age=31536000; includeSubDomains",
                    )
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


async def _idle_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(30)
        await room_manager.cleanup_idle_tables()


async def run_shared_startup() -> None:
    """Run one-time shared DB initialization & reconciliation safely before serving."""
    await database.init_db()
    async with database.AsyncSessionLocal() as db:
        await ensure_default_rooms(db)
        await reconcile_unfinished_rounds(db)
        await ensure_bootstrap_admin(db)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if not getattr(_app.state, "shared_startup_done", False):
        await run_shared_startup()
    cleanup_task = asyncio.create_task(_idle_cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        room_manager.shutdown_all()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    debug=settings.DEBUG,
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "X-Requested-With",
        "X-Room-Token",
    ],
)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(auth_router)
app.include_router(rooms_router)
app.include_router(history_router)
app.include_router(ws_router)


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "app": settings.APP_NAME}
