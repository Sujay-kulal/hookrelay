"""enable pgvector and add ai_summary and error_embedding to events

Revision ID: a8f3c2d1e9b4
Revises: 7c35eab3fd2f
Create Date: 2026-12-31 12:15:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

# revision identifiers, used by Alembic.
revision: str = "a8f3c2d1e9b4"
down_revision: str | None = "7c35eab3fd2f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("events", sa.Column("ai_summary", sa.Text(), nullable=True))
    op.add_column("events", sa.Column("error_embedding", Vector(768), nullable=True))
    op.create_index(
        "idx_events_error_embedding",
        "events",
        ["error_embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"error_embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index("idx_events_error_embedding", table_name="events")
    op.drop_column("events", "error_embedding")
    op.drop_column("events", "ai_summary")
