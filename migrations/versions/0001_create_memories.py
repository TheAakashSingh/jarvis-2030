"""Create durable memory records.

Revision ID: 0001_create_memories
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001_create_memories"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=200), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("retention", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memories_kind_created_at", "memories", ["kind", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_memories_kind_created_at", table_name="memories")
    op.drop_table("memories")
