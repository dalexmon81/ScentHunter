"""Track logical queue job and execution attempt on ingestion runs."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0010_ingestion_run_attempt_metadata"
down_revision = "0009_ingestion_event_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingestion_runs",
        sa.Column("job_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "ingestion_runs",
        sa.Column("attempt_number", sa.Integer(), nullable=True),
    )
    op.create_check_constraint(
        "positive_attempt_number",
        "ingestion_runs",
        "attempt_number IS NULL OR attempt_number > 0",
    )
    op.create_index(
        "uq_ingestion_runs_job_attempt",
        "ingestion_runs",
        ["job_id", "attempt_number"],
        unique=True,
        postgresql_where=sa.text("job_id IS NOT NULL AND attempt_number IS NOT NULL"),
        sqlite_where=sa.text("job_id IS NOT NULL AND attempt_number IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_ingestion_runs_job_attempt", table_name="ingestion_runs")
    op.drop_constraint("positive_attempt_number", "ingestion_runs", type_="check")
    op.drop_column("ingestion_runs", "attempt_number")
    op.drop_column("ingestion_runs", "job_id")
