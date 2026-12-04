import re
import unicodedata
from datetime import datetime, timezone
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    computed_field,
    field_validator,
    model_validator,
)

_DISALLOWED_UNICODE_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
_HAS_LETTER_RE = re.compile(r"[A-Za-z]")
_HAS_DIGIT_RE = re.compile(r"[0-9]")


def has_disallowed_control_chars(value: str) -> bool:
    return any(unicodedata.category(ch) in _DISALLOWED_UNICODE_CATEGORIES for ch in value)


def ensure_utc_datetime(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def serialize_utc_datetime(dt: datetime) -> str:
    return ensure_utc_datetime(dt).isoformat().replace("+00:00", "Z")


UTCDatetime = Annotated[
    datetime,
    AfterValidator(ensure_utc_datetime),
    PlainSerializer(serialize_utc_datetime, return_type=str, when_used="json"),
]


class CaptchaResponse(BaseModel):
    captcha_id: str
    image_data: str
    expires_in: int
    scene: str
    enabled: bool = True


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=30, pattern=r"^[a-zA-Z0-9_]+$")
    nickname: str = Field(..., min_length=1, max_length=30)
    password: str = Field(..., min_length=8, max_length=64)
    captcha_id: str | None = Field(default=None, max_length=64)
    captcha_code: str | None = Field(default=None, max_length=16)

    @field_validator("username", "nickname", mode="before")
    @classmethod
    def strip_text_fields(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("nickname")
    @classmethod
    def validate_nickname(cls, value: str) -> str:
        if not value or has_disallowed_control_chars(value):
            raise ValueError("昵称不能包含控制字符或不可见字符")
        return value

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if any(ch.isspace() for ch in value) or has_disallowed_control_chars(value):
            raise ValueError("密码不能包含空格或控制字符")
        if len(value.encode("utf-8")) > 72:
            raise ValueError("密码字节长度不能超过 72 字节")
        if not _HAS_LETTER_RE.search(value) or not _HAS_DIGIT_RE.search(value):
            raise ValueError("密码至少需要 8 位字符，且必须同时包含字母和数字")
        return value

    @model_validator(mode="after")
    def validate_password_not_username(self) -> "RegisterRequest":
        if self.password.lower() == self.username.lower():
            raise ValueError("密码不能与用户名相同")
        return self


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=64)
    captcha_id: str | None = Field(default=None, max_length=64)
    captcha_code: str | None = Field(default=None, max_length=16)

    @field_validator("username", mode="before")
    @classmethod
    def strip_username(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class GuestLoginRequest(BaseModel):
    captcha_id: str | None = Field(default=None, max_length=64)
    captcha_code: str | None = Field(default=None, max_length=16)


class UserProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    nickname: str
    chips: int
    created_at: UTCDatetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_guest(self) -> bool:
        return self.username.strip().lower().startswith("guest_")


class UpgradeGuestRequest(RegisterRequest):
    pass


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserProfile


class LogoutResponse(BaseModel):
    status: str = "ok"
    message: str = "已退出登录"


class ReliefStatusResponse(BaseModel):
    enabled: bool
    eligible: bool
    reason: str | None = None
    chips: int
    threshold: int
    grant_amount: int
    daily_limit: int
    claimed_today: int
    remaining_today: int
    in_active_round: bool
    next_reset_at: UTCDatetime


class ReliefClaimResponse(BaseModel):
    granted_amount: int
    chips: int
    claimed_today: int
    remaining_today: int
    daily_limit: int
    next_reset_at: UTCDatetime
    message: str
