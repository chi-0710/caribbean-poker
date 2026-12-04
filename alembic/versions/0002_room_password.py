"""Add room password access columns to rooms table

Revision ID: 0002_room_password
Revises: 0001_initial
Create Date: 2026-12-03 13:05:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_room_password"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rooms",
        sa.Column("password_hash", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "rooms",
        sa.Column("password_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("rooms", "password_version")
    op.drop_column("rooms", "password_hash")
