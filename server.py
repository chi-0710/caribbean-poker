import asyncio
import logging
import signal
from collections.abc import Sequence

import uvicorn

from admin_app import admin_app
from app.config import Settings, settings
from main import app as player_app
from main import run_shared_startup

logger = logging.getLogger(__name__)


def build_servers(cfg: Settings | None = None) -> list[uvicorn.Server]:
    """
    Build uvicorn.Server instances for the same-process dual-port deployment:
    - Player port: HOST:PORT -> main:app (default 127.0.0.1:8001)
    - Admin port:  ADMIN_HOST:ADMIN_PORT -> admin_app:admin_app (default 127.0.0.1:8002, if ADMIN_ENABLED)
    """
    active_cfg = cfg or settings
    log_level = "debug" if active_cfg.DEBUG else "info"

    player_config = uvicorn.Config(
        app=player_app,
        host=active_cfg.HOST,
        port=active_cfg.PORT,
        log_level=log_level,
        access_log=True,
    )
    player_server = uvicorn.Server(player_config)
    # Disable uvicorn's per-server signal handlers; server.py manages unified shutdown
    player_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    servers: list[uvicorn.Server] = [player_server]

    if active_cfg.ADMIN_ENABLED:
        admin_config = uvicorn.Config(
            app=admin_app,
            host=active_cfg.ADMIN_HOST,
            port=active_cfg.ADMIN_PORT,
            log_level=log_level,
            access_log=True,
        )
        admin_server = uvicorn.Server(admin_config)
        admin_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        servers.append(admin_server)

    return servers


async def serve_all(servers: Sequence[uvicorn.Server]) -> None:
    """Run all uvicorn servers concurrently in one asyncio event loop with unified graceful exit."""
    loop = asyncio.get_running_loop()

    def _request_shutdown(sig_name: str) -> None:
        logger.info("Received %s; shutting down %d server(s) gracefully...", sig_name, len(servers))
        for srv in servers:
            srv.should_exit = True

    installed_signals: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_shutdown, sig.name)
            installed_signals.append(sig)
        except (NotImplementedError, RuntimeError):
            # Fallback on platforms or non-main threads where add_signal_handler is unavailable
            pass

    async def _run_one(srv: uvicorn.Server) -> None:
        try:
            await srv.serve()
        finally:
            # If one server exits (e.g., bind failure or fatal error), trigger sibling shutdown
            for other in servers:
                if other is not srv:
                    other.should_exit = True

    managed_apps = [
        srv.config.app
        for srv in servers
        if getattr(srv, "config", None) is not None
        and srv.config.app in (player_app, admin_app)
    ]

    try:
        if len(managed_apps) > 1:
            await run_shared_startup()
            for app_obj in managed_apps:
                app_obj.state.shared_startup_done = True
        await asyncio.gather(*(_run_one(srv) for srv in servers))
    finally:
        for app_obj in managed_apps:
            app_obj.state.shared_startup_done = False
        for sig in installed_signals:
            try:
                loop.remove_signal_handler(sig)
            except (NotImplementedError, RuntimeError):
                pass


def main() -> None:
    servers = build_servers(settings)
    if settings.ADMIN_ENABLED:
        logger.info(
            "Starting Caribbean Stud Poker dual-port server: player=%s:%s admin=%s:%s",
            settings.HOST,
            settings.PORT,
            settings.ADMIN_HOST,
            settings.ADMIN_PORT,
        )
    else:
        logger.info(
            "Starting Caribbean Stud Poker player-only server: player=%s:%s (ADMIN_ENABLED=false)",
            settings.HOST,
            settings.PORT,
        )
    asyncio.run(serve_all(servers))


if __name__ == "__main__":
    main()
