"""Track logical queue job and execution attempt on ingestion runs."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0010_ingestion_run_attempt_metadata"
down_revision = "0009_ingestion_event_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ingestion_runs") as batch_op:
        batch_op.add_column(sa.Column("job_id", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("attempt_number", sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            "positive_attempt_number",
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
    with op.batch_alter_table("ingestion_runs") as batch_op:
        batch_op.drop_constraint("positive_attempt_number", type_="check")
        batch_op.drop_column("attempt_number")
        batch_op.drop_column("job_id")
