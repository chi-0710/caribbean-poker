"""Initial MySQL schema for Caribbean Stud Poker

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-02 14:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("nickname", sa.String(length=50), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("chips", sa.BigInteger(), nullable=False, server_default="10000"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "rooms",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("min_ante", sa.BigInteger(), nullable=False, server_default="10"),
        sa.Column("max_ante", sa.BigInteger(), nullable=False, server_default="500"),
        sa.Column("dealer_min_chips", sa.BigInteger(), nullable=False, server_default="2000"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "game_rounds",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("dealer_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("dealer_cards", sa.JSON(), nullable=False),
        sa.Column("dealer_hand_rank", sa.String(length=50), nullable=True),
        sa.Column("dealer_qualified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("dealer_capped", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("dealer_net_profit", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="in_progress"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_game_rounds_room_id", "game_rounds", ["room_id"])
    op.create_index("ix_game_rounds_dealer_user_id", "game_rounds", ["dealer_user_id"])

    op.create_table(
        "round_players",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("round_id", sa.BigInteger(), sa.ForeignKey("game_rounds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seat_no", sa.Integer(), nullable=False),
        sa.Column("cards", sa.JSON(), nullable=False),
        sa.Column("ante_amount", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("bet_amount", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("action", sa.String(length=20), nullable=False, server_default="fold"),
        sa.Column("hand_rank", sa.String(length=50), nullable=True),
        sa.Column("expected_profit", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("actual_profit", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("net_profit", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("result_code", sa.String(length=30), nullable=False, server_default="fold"),
    )
    op.create_index("ix_round_players_round_id", "round_players", ["round_id"])
    op.create_index("ix_round_players_user_id", "round_players", ["user_id"])

    op.create_table(
        "chip_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("round_id", sa.BigInteger(), sa.ForeignKey("game_rounds.id", ondelete="SET NULL"), nullable=True),
        sa.Column("change_amount", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        sa.Column("biz_type", sa.String(length=30), nullable=False),
        sa.Column("remark", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chip_logs_user_id", "chip_logs", ["user_id"])
    op.create_index("ix_chip_logs_round_id", "chip_logs", ["round_id"])


def downgrade() -> None:
    op.drop_table("chip_logs")
    op.drop_table("round_players")
    op.drop_table("game_rounds")
    op.drop_table("rooms")
    op.drop_table("users")
