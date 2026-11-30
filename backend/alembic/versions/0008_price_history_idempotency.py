"""Add retry-safe idempotency keys to price history observations."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0008_price_history_idempotency"
down_revision = "0007_catalog_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "price_history",
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "uq_price_history_idempotency_key",
        "price_history",
        ["idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_price_history_idempotency_key", table_name="price_history")
    op.drop_column("price_history", "idempotency_key")
