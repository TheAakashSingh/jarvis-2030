"""Add provenance, retention expiry and sensitivity to memories.

Revision ID: 0002_memory_lifecycle
Revises: 0001_create_memories
"""
import sqlalchemy as sa
from alembic import op

revision = "0002_memory_lifecycle"
down_revision = "0001_create_memories"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "memories", sa.Column("provenance", sa.Text(), nullable=False, server_default="{}")
    )
    op.add_column(
        "memories", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "memories", sa.Column("sensitive", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_index("ix_memories_expires_at", "memories", ["expires_at"])
    op.create_table(
        "memory_deletion_ledger",
        sa.Column("memory_id", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("memory_id"),
    )


def downgrade() -> None:
    op.drop_table("memory_deletion_ledger")
    op.drop_index("ix_memories_expires_at", table_name="memories")
    op.drop_column("memories", "sensitive")
    op.drop_column("memories", "expires_at")
    op.drop_column("memories", "provenance")
