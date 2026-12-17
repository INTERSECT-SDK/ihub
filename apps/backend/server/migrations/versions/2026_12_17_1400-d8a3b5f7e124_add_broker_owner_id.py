"""Add owner_id to broker so global brokers have a creator.

Revision ID: d8a3b5f7e124
Revises: c7f2a9e4d013
Create Date: 2026-12-17 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8a3b5f7e124"
down_revision: str | None = "c7f2a9e4d013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a nullable owner; existing rows stay ownerless."""
    op.add_column("broker", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_broker_owner_id_authorizeduser",
        "broker",
        "authorizeduser",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop the owner column."""
    op.drop_constraint("fk_broker_owner_id_authorizeduser", "broker", type_="foreignkey")
    op.drop_column("broker", "owner_id")
