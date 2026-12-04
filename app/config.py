import hashlib
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRET_KEYS = {
    "",
    "dev-local-secret-key-caribbean-stud-poker-2026",
    "replace-with-a-64-char-random-secret-key",
    "change-me-to-a-long-random-secret-key-in-production",
    "replace-with-a-64-char-random-admin-secret-key",
    "change-me-to-another-long-random-admin-secret-key-in-production",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Caribbean Stud Poker"
    DEBUG: bool = True
    HOST: str = "127.0.0.1"
    PORT: int = 8001

    SECRET_KEY: str = "dev-local-secret-key-caribbean-stud-poker-2026"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    ROOM_ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    ROOM_UNLOCK_MAX_FAILED_ATTEMPTS: int = 5
    ROOM_UNLOCK_LOCKOUT_SECONDS: int = 180

    # Admin port & security
    ADMIN_ENABLED: bool = True
    ADMIN_HOST: str = "127.0.0.1"
    ADMIN_PORT: int = 8002
    ADMIN_JWT_SECRET_KEY: str = ""
    ADMIN_TOKEN_EXPIRE_MINUTES: int = 480
    ADMIN_BOOTSTRAP_USERNAME: str = "admin"
    ADMIN_BOOTSTRAP_PASSWORD: str = ""
    ADMIN_BOOTSTRAP_DISPLAY_NAME: str = "系统管理员"
    ADMIN_BOOTSTRAP_FORCE_RESET: bool = False
    ADMIN_CORS_ORIGINS: str = (
        "http://localhost:5174,http://127.0.0.1:5174,"
        "http://localhost:8002,http://127.0.0.1:8002"
    )
    ADMIN_MAX_CHIP_ADJUST: int = 10_000_000
    ADMIN_EXPOSE_LIVE_CARDS: bool = False

    DATABASE_URL: str = (
        "mysql+aiomysql://poker_user:poker_pass@127.0.0.1:3306/caribbean_poker?charset=utf8mb4"
    )
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE: int = 3600
    DB_AUTO_CREATE_TABLES: bool | None = None

    INITIAL_CHIPS: int = 10000
    GUEST_ENABLED: bool = True
    GUEST_INITIAL_CHIPS: int = 5000
    GUEST_MAX_ACTIVE_ROOMS: int = 1
    GUEST_CREATE_MAX_PER_HOUR: int = 3
    GUEST_CREATE_WINDOW_SECONDS: int = 3600
    RELIEF_ENABLED: bool = True
    RELIEF_THRESHOLD: int = 500
    RELIEF_AMOUNT: int = 2000
    RELIEF_DAILY_LIMIT: int = 3
    RELIEF_TIMEZONE_OFFSET_HOURS: int = 8
    BETTING_TIMEOUT_SECONDS: int = 20
    ACTION_TIMEOUT_SECONDS: int = 30
    SHOWDOWN_DELAY_SECONDS: int = 9
    AUTO_START_DELAY_SECONDS: int = 3
    DISCONNECT_GRACE_SECONDS: int = 30
    AFK_READY_TIMEOUT_SECONDS: int = 300
    ROOM_IDLE_TTL_SECONDS: int = 600
    MAX_ACTIVE_ROOMS_PER_USER: int = 5
    MAX_TOTAL_ACTIVE_ROOMS: int = 50
    AUTH_RATE_LIMIT_MAX_REQUESTS: int = 30
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_CAPTCHA_ENABLED: bool = True
    AUTH_CAPTCHA_TTL_SECONDS: int = 120
    AUTH_CAPTCHA_MAX_ENTRIES: int = 10_000
    JWT_ISSUER: str = "caribbean-stud-poker"
    LOGIN_MAX_FAILED_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_SECONDS: int = 300
    TRUSTED_PROXIES: str = "127.0.0.1,::1"
    WS_MAX_MESSAGES_PER_WINDOW: int = 40
    WS_RATE_LIMIT_WINDOW_SECONDS: int = 10
    WS_MAX_MESSAGE_BYTES: int = 4096

    CORS_ORIGINS: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8000,http://127.0.0.1:8000"
    )

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        if not self.DATABASE_URL.startswith("mysql+"):
            raise ValueError(
                "DATABASE_URL must use an async MySQL driver (e.g. mysql+aiomysql://...)."
            )
        if self.BETTING_TIMEOUT_SECONDS < 5:
            raise ValueError("BETTING_TIMEOUT_SECONDS must be at least 5 seconds.")

        player_key = self.SECRET_KEY.strip()
        admin_key = self.ADMIN_JWT_SECRET_KEY.strip()

        if not self.DEBUG:
            if player_key in _INSECURE_SECRET_KEYS or len(player_key) < 32:
                raise ValueError(
                    "Production mode (DEBUG=false) requires a strong SECRET_KEY (>= 32 chars, non-default)."
                )
            if self.ADMIN_ENABLED:
                if admin_key in _INSECURE_SECRET_KEYS or len(admin_key) < 32:
                    raise ValueError(
                        "Production mode (DEBUG=false) with ADMIN_ENABLED=true requires a strong ADMIN_JWT_SECRET_KEY (>= 32 chars, non-default)."
                    )
                if admin_key == player_key:
                    raise ValueError(
                        "ADMIN_JWT_SECRET_KEY must be different from SECRET_KEY."
                    )
        else:
            if not admin_key:
                self.ADMIN_JWT_SECRET_KEY = hashlib.sha256(
                    f"caribbean-admin-jwt::{self.SECRET_KEY}".encode("utf-8")
                ).hexdigest()
            elif self.ADMIN_ENABLED and admin_key == player_key:
                raise ValueError(
                    "ADMIN_JWT_SECRET_KEY must be different from SECRET_KEY."
                )

        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def admin_cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.ADMIN_CORS_ORIGINS.split(",") if o.strip()]

    @property
    def trusted_proxies_list(self) -> list[str]:
        return [p.strip() for p in self.TRUSTED_PROXIES.split(",") if p.strip()]

    @property
    def should_auto_create_tables(self) -> bool:
        if self.DB_AUTO_CREATE_TABLES is not None:
            return bool(self.DB_AUTO_CREATE_TABLES)
        return bool(self.DEBUG)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
