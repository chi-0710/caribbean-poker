"""Add max_loss_per_round column to rooms table

Revision ID: 0004_room_max_loss
Revises: 0003_admin_panel
Create Date: 2026-12-03 16:50:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_room_max_loss"
down_revision: Union[str, None] = "0003_admin_panel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rooms",
        sa.Column("max_loss_per_round", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rooms", "max_loss_per_round")
