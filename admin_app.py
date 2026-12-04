from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app import database
from app.api.admin import router as admin_router
from app.config import settings
from app.services.admin_service import ensure_bootstrap_admin
from main import SecurityHeadersMiddleware

DIST_ADMIN_DIR = Path(__file__).resolve().parent / "frontend" / "dist-admin"


@asynccontextmanager
async def admin_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if not getattr(_app.state, "shared_startup_done", False):
        await database.init_db()
        async with database.AsyncSessionLocal() as db:
            await ensure_bootstrap_admin(db)
    yield


admin_app = FastAPI(
    title=f"{settings.APP_NAME} Admin",
    version="1.0.0",
    debug=settings.DEBUG,
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
    lifespan=admin_lifespan,
)

admin_app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.admin_cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "X-Requested-With",
    ],
)
admin_app.add_middleware(SecurityHeadersMiddleware)

admin_app.include_router(admin_router)
# Also expose admin API under /v2/admin/api/admin/* so dist-admin bundles built with
# VITE_ADMIN_BASE_PATH=/v2/admin/ work directly on port 8002 without requiring Nginx rewrites.
admin_app.include_router(admin_router, prefix="/v2/admin", include_in_schema=False)


@admin_app.api_route(
    "/api/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
    include_in_schema=False,
)
@admin_app.api_route(
    "/v2/admin/api/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
    include_in_schema=False,
)
async def unknown_admin_api(rest: str) -> None:
    _ = rest
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


@admin_app.get("/{full_path:path}", include_in_schema=False)
async def serve_admin_spa(full_path: str) -> FileResponse:
    normalized = full_path.lstrip("/")
    if (
        normalized == "api"
        or normalized.startswith("api/")
        or normalized == "v2/admin/api"
        or normalized.startswith("v2/admin/api/")
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    dist_root = DIST_ADMIN_DIR.resolve()
    if not dist_root.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin frontend static bundle not found",
        )

    if normalized:
        for rel_path in (
            normalized,
            normalized.removeprefix("v2/admin/") if normalized.startswith("v2/admin/") else "",
        ):
            if not rel_path:
                continue
            candidate = (dist_root / rel_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)

    index_file = dist_root / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Admin frontend index.html not found",
    )
