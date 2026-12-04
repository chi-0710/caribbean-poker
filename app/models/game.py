from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.user import utc_now


class GameRound(Base):
    __tablename__ = "game_rounds"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rooms.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    dealer_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    dealer_cards: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    dealer_hand_rank: Mapped[str | None] = mapped_column(String(50), nullable=True)
    dealer_qualified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dealer_capped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dealer_net_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="in_progress")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    settled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    players: Mapped[list["RoundPlayer"]] = relationship(
        back_populates="game_round",
        cascade="all, delete-orphan",
    )


class RoundPlayer(Base):
    __tablename__ = "round_players"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("game_rounds.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    seat_no: Mapped[int] = mapped_column(Integer, nullable=False)
    cards: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    ante_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    bet_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    action: Mapped[str] = mapped_column(String(20), nullable=False, default="fold")
    hand_rank: Mapped[str | None] = mapped_column(String(50), nullable=True)
    expected_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    actual_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    net_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    result_code: Mapped[str] = mapped_column(String(30), nullable=False, default="fold")

    game_round: Mapped[GameRound] = relationship(back_populates="players")


class ChipLog(Base):
    __tablename__ = "chip_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    round_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("game_rounds.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    change_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    biz_type: Mapped[str] = mapped_column(String(30), nullable=False)
    remark: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
