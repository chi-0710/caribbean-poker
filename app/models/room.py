from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.user import utc_now


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    min_ante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=10)
    max_ante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=500)
    dealer_min_chips: Mapped[int] = mapped_column(BigInteger, nullable=False, default=2000)
    max_loss_per_round: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    betting_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    room_type: Mapped[str] = mapped_column(String(20), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    password_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
