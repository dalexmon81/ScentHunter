"""Track queue lease heartbeats separately from original job start time."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0011_queue_lease_heartbeat"
down_revision = "0010_ingestion_run_attempt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingestion_queue_jobs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE ingestion_queue_jobs SET heartbeat_at = started_at "
        "WHERE status = 'running' AND heartbeat_at IS NULL"
    )
    op.drop_index("ix_ingestion_queue_stale", table_name="ingestion_queue_jobs")
    op.create_index(
        "ix_ingestion_queue_stale",
        "ingestion_queue_jobs",
        ["status", "heartbeat_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ingestion_queue_stale", table_name="ingestion_queue_jobs")
    op.create_index(
        "ix_ingestion_queue_stale",
        "ingestion_queue_jobs",
        ["status", "started_at"],
    )
    op.drop_column("ingestion_queue_jobs", "heartbeat_at")
