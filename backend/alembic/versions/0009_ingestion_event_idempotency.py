"""Make raw ingestion events and promotion audits replay-safe."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0009_ingestion_event_idempotency"
down_revision = "0008_price_history_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingestion_raw",
        sa.Column("idempotency_key", sa.String(length=512), nullable=True),
    )
    op.create_index(
        "uq_ingestion_raw_idempotency_key",
        "ingestion_raw",
        ["idempotency_key"],
        unique=True,
    )
    with op.batch_alter_table("match_audit") as batch_op:
        batch_op.add_column(
            sa.Column(
                "ingestion_raw_id",
                sa.Uuid(),
                sa.ForeignKey("ingestion_raw.id", ondelete="SET NULL"),
                nullable=True,
            )
        )
    op.create_index(
        "uq_match_audit_ingestion_raw_id",
        "match_audit",
        ["ingestion_raw_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_match_audit_ingestion_raw_id", table_name="match_audit")
    with op.batch_alter_table("match_audit") as batch_op:
        batch_op.drop_column("ingestion_raw_id")
    op.drop_index("uq_ingestion_raw_idempotency_key", table_name="ingestion_raw")
    op.drop_column("ingestion_raw", "idempotency_key")
