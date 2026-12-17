"""Add owner_id to llm so global servers have a creator.

Revision ID: b5e1c3a7d902
Revises: a3d9f1c7b2e4
Create Date: 2026-12-17 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5e1c3a7d902"
down_revision: str | None = "a3d9f1c7b2e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a nullable owner; existing rows stay ownerless."""
    op.add_column("llm", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_llm_owner_id_authorizeduser",
        "llm",
        "authorizeduser",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop the owner column."""
    op.drop_constraint("fk_llm_owner_id_authorizeduser", "llm", type_="foreignkey")
    op.drop_column("llm", "owner_id")
