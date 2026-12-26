"""Store the embedding model name and dimension with each vector.

Revision ID: 0002_embedding_model
Revises: 0001_initial
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_embedding_model"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE embeddings ADD COLUMN IF NOT EXISTS embed_model TEXT")
    op.execute("ALTER TABLE embeddings ADD COLUMN IF NOT EXISTS embed_dimensions INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE embeddings DROP COLUMN IF EXISTS embed_dimensions")
    op.execute("ALTER TABLE embeddings DROP COLUMN IF EXISTS embed_model")
