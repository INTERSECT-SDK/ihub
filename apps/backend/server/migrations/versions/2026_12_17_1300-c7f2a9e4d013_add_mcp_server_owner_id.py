"""Add owner_id to mcpserver so global servers have a creator.

Revision ID: c7f2a9e4d013
Revises: b5e1c3a7d902
Create Date: 2026-12-17 13:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7f2a9e4d013"
down_revision: str | None = "b5e1c3a7d902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a nullable owner; existing rows stay ownerless."""
    op.add_column("mcpserver", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_mcpserver_owner_id_authorizeduser",
        "mcpserver",
        "authorizeduser",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop the owner column."""
    op.drop_constraint("fk_mcpserver_owner_id_authorizeduser", "mcpserver", type_="foreignkey")
    op.drop_column("mcpserver", "owner_id")
