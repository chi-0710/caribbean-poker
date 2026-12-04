"""Add betting_timeout_seconds column to rooms table

Revision ID: 0005_room_betting_timeout
Revises: 0004_room_max_loss
Create Date: 2026-12-03 17:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_room_betting_timeout"
down_revision: Union[str, None] = "0004_room_max_loss"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rooms",
        sa.Column(
            "betting_timeout_seconds",
            sa.Integer(),
            nullable=False,
            server_default="20",
        ),
    )


def downgrade() -> None:
    op.drop_column("rooms", "betting_timeout_seconds")
