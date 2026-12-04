import re
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.auth import UTCDatetime, has_disallowed_control_chars

_HAS_LETTER_RE = re.compile(r"[A-Za-z]")
_HAS_DIGIT_RE = re.compile(r"[0-9]")

T = TypeVar("T")


def _validate_strong_password(value: str) -> str:
    if any(ch.isspace() for ch in value) or has_disallowed_control_chars(value):
        raise ValueError("密码不能包含空格或控制字符")
    if len(value.encode("utf-8")) > 72:
        raise ValueError("密码字节长度不能超过 72 字节")
    if not _HAS_LETTER_RE.search(value) or not _HAS_DIGIT_RE.search(value):
        raise ValueError("密码至少需要 8 位字符，且必须同时包含字母和数字")
    return value


def _validate_room_password(value: str | None) -> str | None:
    if value is None:
        return None
    if not value.strip():
        return None
    if any(ch.isspace() for ch in value) or has_disallowed_control_chars(value):
        raise ValueError("房间密码不能包含空白字符或控制字符")
    if not (4 <= len(value) <= 32):
        raise ValueError("房间密码长度需为 4~32 位")
    if len(value.encode("utf-8")) > 72:
        raise ValueError("房间密码字节长度不能超过 72 字节")
    return value


def _validate_clean_text(value: str, field_label: str) -> str:
    if not value or has_disallowed_control_chars(value):
        raise ValueError(f"{field_label}不能为空且不能包含控制字符")
    return value


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class AdminActionResponse(BaseModel):
    status: str = "ok"
    message: str


# ---------- Auth & Admin Account ----------


class AdminLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=64)
    captcha_id: str | None = Field(default=None, max_length=64)
    captcha_code: str | None = Field(default=None, max_length=16)

    @field_validator("username", mode="before")
    @classmethod
    def strip_username(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AdminProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str
    role: str
    is_active: bool
    last_login_at: UTCDatetime | None = None
    created_at: UTCDatetime


class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    admin: AdminProfile


class AdminChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=64)
    new_password: str = Field(..., min_length=8, max_length=64)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_strong_password(value)

    @model_validator(mode="after")
    def validate_different_password(self) -> "AdminChangePasswordRequest":
        if self.new_password == self.current_password:
            raise ValueError("新密码不能与当前密码相同")
        return self


# ---------- Dashboard Overview ----------


class DashboardRoomOnlineItem(BaseModel):
    room_id: int
    room_name: str
    phase: str
    has_dealer: bool
    dealer_nickname: str | None = None
    player_count: int
    max_players: int = 6
    online_connections: int
    online_users: int


class DashboardOverview(BaseModel):
    total_users: int
    banned_users: int
    today_new_users: int
    total_chips_in_circulation: int
    online_connections: int
    online_users_count: int
    active_rooms_count: int
    playing_tables_count: int
    today_rounds_count: int
    total_rounds_count: int
    today_dealer_net_profit: int
    live_rooms: list[DashboardRoomOnlineItem] = Field(default_factory=list)
    server_time: UTCDatetime


# ---------- Chip Logs ----------


class AdminChipLogItem(BaseModel):
    id: int
    user_id: int
    username: str
    nickname: str
    round_id: int | None = None
    change_amount: int
    balance_after: int
    biz_type: str
    remark: str
    created_at: UTCDatetime


# ---------- Users Management ----------


class AdminUserItem(BaseModel):
    id: int
    username: str
    nickname: str
    chips: int
    is_bot: bool = False
    is_banned: bool = False
    banned_reason: str | None = None
    banned_at: UTCDatetime | None = None
    token_version: int = 1
    is_online: bool = False
    seated_room_id: int | None = None
    created_at: UTCDatetime


class AdminUserStats(BaseModel):
    rounds_played: int = 0
    rounds_as_dealer: int = 0
    rounds_as_player: int = 0
    total_net_profit: int = 0
    total_admin_adjust: int = 0


class AdminUserDetail(AdminUserItem):
    stats: AdminUserStats
    recent_chip_logs: list[AdminChipLogItem] = Field(default_factory=list)


class AdminBanUserRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _validate_clean_text(value, "封禁原因")


class AdminBanUserResponse(BaseModel):
    user: AdminUserItem
    table_action: str = "none"  # none | removed_immediately | leave_after_round
    disconnected_connections: int = 0


class AdminUnbanUserRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_clean_text(value, "解封备注")


class AdminResetUserPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=64)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_strong_password(value)


class AdminAdjustChipsRequest(BaseModel):
    delta: int = Field(..., description="非零筹码变更额，正数为发放，负数为扣减")
    reason: str = Field(..., min_length=1, max_length=255)

    @field_validator("delta")
    @classmethod
    def validate_delta(cls, value: int) -> int:
        if value == 0:
            raise ValueError("调账金额不能为 0")
        return value

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _validate_clean_text(value, "调账原因")


class AdminAdjustChipsResponse(BaseModel):
    user_id: int
    username: str
    chips_before: int
    delta: int
    chips_after: int
    chip_log_id: int
    reason: str
    dealer_auto_stood_down: bool = False


# ---------- Rooms & Live Tables ----------


class AdminRoomItem(BaseModel):
    id: int
    name: str
    min_ante: int
    max_ante: int
    dealer_min_chips: int
    max_loss_per_round: int | None = None
    betting_timeout_seconds: int = 20
    room_type: str = "normal"
    status: str
    is_private: bool = False
    created_by: int | None = None
    creator_username: str | None = None
    has_dealer: bool = False
    dealer_nickname: str | None = None
    player_count: int = 0
    max_players: int = 6
    phase: str = "WAITING"
    online_connections: int = 0
    created_at: UTCDatetime


class AdminRoomCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    min_ante: int = Field(10, ge=1, le=100000)
    max_ante: int = Field(500, ge=1, le=1000000)
    dealer_min_chips: int = Field(2000, ge=100, le=10000000)
    max_loss_per_round: int | None = Field(default=None, ge=1, le=100000000)
    betting_timeout_seconds: int = Field(20, ge=5, le=120)
    password: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _validate_clean_text(value, "房间名称")

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
        return _validate_room_password(value)

    @model_validator(mode="after")
    def validate_bounds(self) -> "AdminRoomCreateRequest":
        if self.max_ante < self.min_ante:
            raise ValueError("max_ante must be greater than or equal to min_ante")
        if self.dealer_min_chips < self.min_ante * 10:
            raise ValueError("dealer_min_chips must be at least 10x min_ante")
        if self.max_loss_per_round is not None and self.max_loss_per_round < self.max_ante:
            raise ValueError("max_loss_per_round must be greater than or equal to max_ante")
        return self


class AdminRoomUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    min_ante: int | None = Field(default=None, ge=1, le=100000)
    max_ante: int | None = Field(default=None, ge=1, le=1000000)
    dealer_min_chips: int | None = Field(default=None, ge=100, le=10000000)
    max_loss_per_round: int | None = Field(default=None, ge=1, le=100000000)
    clear_max_loss_per_round: bool = False
    betting_timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    password: str | None = None
    clear_password: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_clean_text(value, "房间名称")

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
        return _validate_room_password(value)

    @model_validator(mode="after")
    def validate_consistency(self) -> "AdminRoomUpdateRequest":
        if self.clear_password and self.password is not None:
            raise ValueError("不能同时设置新密码和清除密码")
        if self.clear_max_loss_per_round and self.max_loss_per_round is not None:
            raise ValueError("不能同时设置单局止损封顶和清除封顶")
        if self.min_ante is not None and self.max_ante is not None:
            if self.max_ante < self.min_ante:
                raise ValueError("max_ante must be greater than or equal to min_ante")
        if self.min_ante is not None and self.dealer_min_chips is not None:
            if self.dealer_min_chips < self.min_ante * 10:
                raise ValueError("dealer_min_chips must be at least 10x min_ante")
        if self.max_ante is not None and self.max_loss_per_round is not None:
            if self.max_loss_per_round < self.max_ante:
                raise ValueError("max_loss_per_round must be greater than or equal to max_ante")
        return self


class AdminForceCloseRoomRequest(BaseModel):
    reason: str = Field(default="管理员强制关闭房间", min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _validate_clean_text(value, "关房原因")


class AdminForceCloseRoomResponse(BaseModel):
    room_id: int
    closed: bool
    aborted_round_id: int | None = None
    refunded_users: dict[int, int] = Field(default_factory=dict)
    total_refunded: int = 0
    disconnected_connections: int = 0


class AdminReopenRoomRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_clean_text(value, "重新开启原因")


class AdminTableDealerSeat(BaseModel):
    seat_no: int = 0
    user_id: int
    username: str
    nickname: str
    chips: int
    is_ready: bool
    is_bot: bool
    leave_after_round: bool
    online: bool
    cards: list[str | None] = Field(default_factory=list)
    hand_rank: str | None = None
    qualified: bool | None = None


class AdminTablePlayerSeat(BaseModel):
    seat_no: int
    user_id: int
    username: str
    nickname: str
    chips: int
    is_ready: bool
    is_bot: bool
    in_round: bool
    leave_after_round: bool
    online: bool
    ante: int
    bet: int
    action: str | None = None
    cards: list[str | None] = Field(default_factory=list)
    hand_rank: str | None = None


class AdminTableSnapshot(BaseModel):
    room_id: int
    room_name: str
    status: str = "active"
    is_private: bool = False
    phase: str
    round_seq: int
    current_round_id: int | None = None
    deadline_ts: float | None = None
    server_now_ts: float
    notice: str
    closed: bool = False
    created_by: int | None = None
    min_ante: int
    max_ante: int
    dealer_min_chips: int
    max_loss_per_round: int | None = None
    betting_timeout_seconds: int = 20
    live_cards_masked: bool = True
    online_connections: int = 0
    online_user_ids: list[int] = Field(default_factory=list)
    dealer: AdminTableDealerSeat | None = None
    players: list[AdminTablePlayerSeat | None] = Field(default_factory=list)
    last_settlement: dict[str, Any] | None = None


class AdminAbortRoundRequest(BaseModel):
    reason: str = Field(default="管理员中止本局", min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _validate_clean_text(value, "中止原因")


class AdminAbortRoundResponse(BaseModel):
    room_id: int
    aborted_phase: str
    aborted_round_id: int | None = None
    refunded_users: dict[int, int] = Field(default_factory=dict)
    total_refunded: int = 0


class AdminKickUserRequest(BaseModel):
    user_id: int | None = Field(default=None, ge=1)
    reason: str = Field(default="管理员将你移出房间", min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        if value is None:
            return "管理员将你移出房间"
        return value.strip() if isinstance(value, str) else value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _validate_clean_text(value, "移出原因")


class AdminKickUserResponse(BaseModel):
    room_id: int
    user_id: int
    was_seated: bool
    role: str | None = None
    seat_no: int | None = None
    disconnected_connections: int = 0


# ---------- Game Rounds ----------


class AdminRoundPlayerOut(BaseModel):
    user_id: int
    username: str
    nickname: str
    seat_no: int
    cards: list[str] = Field(default_factory=list)
    ante_amount: int
    bet_amount: int
    action: str
    hand_rank: str | None = None
    expected_profit: int
    actual_profit: int
    net_profit: int
    result_code: str


class AdminRoundItem(BaseModel):
    id: int
    room_id: int
    room_name: str
    dealer_user_id: int
    dealer_username: str
    dealer_nickname: str
    dealer_hand_rank: str | None = None
    dealer_qualified: bool
    dealer_capped: bool
    dealer_net_profit: int
    player_count: int = 0
    status: str
    started_at: UTCDatetime
    settled_at: UTCDatetime | None = None


class AdminRoundDetail(AdminRoundItem):
    dealer_cards: list[str] = Field(default_factory=list)
    players: list[AdminRoundPlayerOut] = Field(default_factory=list)
    chip_logs: list[AdminChipLogItem] = Field(default_factory=list)


# ---------- Audit Logs ----------


class AdminAuditLogItem(BaseModel):
    id: int
    admin_id: int | None = None
    admin_username: str
    action: str
    target_type: str
    target_id: str | None = None
    detail: dict[str, Any] | None = None
    ip_address: str
    created_at: UTCDatetime


# ---------- Paginated Response Type Aliases ----------

AdminUserListResponse = PaginatedResponse[AdminUserItem]
AdminRoomListResponse = PaginatedResponse[AdminRoomItem]
AdminRoundListResponse = PaginatedResponse[AdminRoundItem]
AdminChipLogListResponse = PaginatedResponse[AdminChipLogItem]
AdminAuditLogListResponse = PaginatedResponse[AdminAuditLogItem]
