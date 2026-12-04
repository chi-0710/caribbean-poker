from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import SlidingWindowRateLimiter, extract_client_ip
from app.config import settings
from app.database import get_db
from app.models.admin import AdminUser
from app.security import decode_admin_access_token

admin_bearer_scheme = HTTPBearer(auto_error=False)

admin_auth_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.AUTH_RATE_LIMIT_MAX_REQUESTS,
    window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
)

admin_captcha_rate_limiter = SlidingWindowRateLimiter(
    max_requests=max(60, settings.AUTH_RATE_LIMIT_MAX_REQUESTS * 2),
    window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
)


def extract_admin_client_ip(request: Request) -> str:
    """Resolve admin client IP safely via the shared trusted-proxy extractor."""
    return extract_client_ip(request)


def rate_limit_admin_auth(request: Request) -> None:
    client_ip = extract_admin_client_ip(request)
    admin_auth_rate_limiter.check(client_ip)


def rate_limit_admin_captcha(request: Request) -> None:
    client_ip = extract_admin_client_ip(request)
    admin_captcha_rate_limiter.check(client_ip)


async def get_current_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供有效的管理员登录凭证",
        )

    payload = decode_admin_access_token(credentials.credentials)
    if payload is None or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员登录凭证无效或已过期",
        )

    try:
        admin_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员登录凭证格式错误",
        )

    admin = await db.get(AdminUser, admin_id)
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员账号不存在",
        )

    if not admin.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="管理员账号已被停用",
        )

    token_tv = payload.get("tv")
    if isinstance(token_tv, bool) or not isinstance(token_tv, int) or token_tv != admin.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员登录凭证已失效，请重新登录",
        )

    return admin
