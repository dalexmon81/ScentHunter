"""Allocate Celery execution attempts atomically across broker redeliveries."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0012_celery_job_attempts"
down_revision = "0011_queue_lease_heartbeat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "celery_job_attempts",
        sa.Column("job_id", sa.String(length=255), primary_key=True, nullable=False),
        sa.Column("last_attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("last_attempt > 0", name="positive_last_attempt"),
    )


def downgrade() -> None:
    op.drop_table("celery_job_attempts")
