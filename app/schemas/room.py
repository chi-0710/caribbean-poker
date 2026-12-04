from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.auth import UTCDatetime, has_disallowed_control_chars


class RoomCreateRequest(BaseModel):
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
    def validate_name_chars(cls, value: str) -> str:
        if has_disallowed_control_chars(value):
            raise ValueError("房间名称不能包含控制字符或不可见字符")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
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

    @model_validator(mode="after")
    def validate_bounds(self) -> "RoomCreateRequest":
        if self.max_ante < self.min_ante:
            raise ValueError("max_ante must be greater than or equal to min_ante")
        if self.dealer_min_chips < self.min_ante * 10:
            raise ValueError("dealer_min_chips must be at least 10x min_ante")
        if self.max_loss_per_round is not None and self.max_loss_per_round < self.max_ante:
            raise ValueError("max_loss_per_round must be greater than or equal to max_ante")
        return self


class RoomUnlockRequest(BaseModel):
    password: str = Field(default="", max_length=128)


class RoomUnlockResponse(BaseModel):
    room_id: int
    room_token: str
    expires_in: int


class RoomSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    min_ante: int
    max_ante: int
    dealer_min_chips: int
    max_loss_per_round: int | None = None
    betting_timeout_seconds: int = 20
    status: str
    created_at: UTCDatetime
    is_private: bool = False
    created_by: int | None = None
    has_access: bool = True
    has_dealer: bool = False
    dealer_nickname: str | None = None
    player_count: int = 0
    max_players: int = 6
    phase: str = "WAITING"


class ChipLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    round_id: int | None
    change_amount: int
    balance_after: int
    biz_type: str
    remark: str
    created_at: UTCDatetime


class RoundPlayerHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    nickname: str
    seat_no: int
    cards: list[str]
    ante_amount: int
    bet_amount: int
    action: str
    hand_rank: str | None
    expected_profit: int
    actual_profit: int
    net_profit: int
    result_code: str


class GameRoundHistoryOut(BaseModel):
    id: int
    room_id: int
    room_name: str
    dealer_user_id: int
    dealer_nickname: str
    dealer_cards: list[str]
    dealer_hand_rank: str | None
    dealer_qualified: bool
    dealer_capped: bool
    dealer_net_profit: int
    status: str
    started_at: UTCDatetime
    settled_at: UTCDatetime | None
    players: list[RoundPlayerHistoryOut]


class RoomUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    min_ante: int | None = Field(default=None, ge=1, le=100000)
    max_ante: int | None = Field(default=None, ge=1, le=1000000)
    dealer_min_chips: int | None = Field(default=None, ge=100, le=10000000)
    max_loss_per_round: int | None = Field(default=None, ge=1, le=100000000)
    clear_max_loss_per_round: bool = False
    betting_timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    password_mode: Literal["keep", "set", "clear"] = "keep"
    password: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def validate_name_chars(cls, value: str | None) -> str | None:
        if value is not None and has_disallowed_control_chars(value):
            raise ValueError("房间名称不能包含控制字符或不可见字符")
        return value

    @model_validator(mode="after")
    def validate_password_mode(self) -> "RoomUpdateRequest":
        if self.password_mode == "set":
            pwd = self.password or ""
            if any(ch.isspace() for ch in pwd) or has_disallowed_control_chars(pwd):
                raise ValueError("房间密码不能包含空白字符或控制字符")
            if not (4 <= len(pwd) <= 32):
                raise ValueError("房间密码长度需为 4~32 位")
            if len(pwd.encode("utf-8")) > 72:
                raise ValueError("房间密码字节长度不能超过 72 字节")
        return self


class RoomOwnerKickRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    reason: str = Field(default="房主已将你移出房间", max_length=120)


class PracticeRoomRequest(BaseModel):
    level: Literal["rookie", "standard"] = "rookie"
    bot_players: int = Field(default=1, ge=0, le=3)


class QuickJoinResponse(BaseModel):
    room_id: int
    room_name: str
    auto_sit: bool = True
    suggested_seat_no: int | None = None
    reason: str = ""


class CareerTrendPoint(BaseModel):
    round_id: int
    settled_at: UTCDatetime | None
    role: Literal["dealer", "player"]
    hand_rank: str | None
    net_profit: int
    cumulative_profit: int


class CareerStatsOut(BaseModel):
    total_rounds: int
    rounds_as_dealer: int
    rounds_as_player: int
    wins: int
    losses: int
    pushes: int
    folds: int
    win_rate: float
    total_net_profit: int
    dealer_net_profit: int
    player_net_profit: int
    best_single_win: int
    worst_single_loss: int
    best_hand_rank: str | None = None
    current_streak: int = 0
    max_win_streak: int = 0
    hand_rank_counts: dict[str, int] = Field(default_factory=dict)
    trend_baseline_profit: int = 0
    trend_points: list[CareerTrendPoint] = Field(default_factory=list)


class PaginatedRoundHistoryOut(BaseModel):
    items: list[GameRoundHistoryOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class PaginatedChipLogsOut(BaseModel):
    items: list[ChipLogOut]
    total: int
    limit: int
    offset: int
    has_more: bool
