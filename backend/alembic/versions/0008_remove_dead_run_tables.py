"""Remove dead DiscoveryRun/ExtractionRun stage-run tables.

The DiscoveryRun and ExtractionRun models were never instantiated or queried
by production code, workers, scripts or tests: the tables only ever held 0
rows (backup/restore drill 2026-12-04). Dropping them is safe; the downgrade
recreates both tables exactly as migration 0007 defined them.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0008_remove_dead_run_tables"
down_revision = "0007_catalog_identity"
branch_labels = None
depends_on = None


def _existing_tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade():
    existing = _existing_tables()
    if "extraction_runs" in existing:
        op.drop_index("ix_extraction_runs_ingestion_run_id", table_name="extraction_runs")
        op.drop_index("ix_extraction_runs_store_product_started_at", table_name="extraction_runs")
        op.drop_index("ix_extraction_runs_store_started_at", table_name="extraction_runs")
        op.drop_table("extraction_runs")
    if "discovery_runs" in existing:
        op.drop_index("ix_discovery_runs_ingestion_run_id", table_name="discovery_runs")
        op.drop_index("ix_discovery_runs_store_started_at", table_name="discovery_runs")
        op.drop_table("discovery_runs")


def downgrade():
    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ingestion_run_id", sa.Uuid(), sa.ForeignKey("ingestion_runs.id", ondelete="SET NULL")),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("query_text", sa.Text()),
        sa.Column("discovery_method", sa.String(40), nullable=False),
        sa.Column("source_url", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(24), nullable=False, server_default="running"),
        sa.Column("pages_scanned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("products_seen", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("products_new", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("products_existing", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.CheckConstraint(
            "status IN ('running','completed','partial','failed')",
            name="ck_discovery_runs_status",
        ),
        sa.CheckConstraint(
            "pages_scanned >= 0 AND products_seen >= 0 AND products_new >= 0 AND products_existing >= 0",
            name="ck_discovery_runs_nonnegative_counters",
        ),
    )
    op.create_index("ix_discovery_runs_store_started_at", "discovery_runs", ["store_id", "started_at"])
    op.create_index("ix_discovery_runs_ingestion_run_id", "discovery_runs", ["ingestion_run_id"])

    op.create_table(
        "extraction_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ingestion_run_id", sa.Uuid(), sa.ForeignKey("ingestion_runs.id", ondelete="SET NULL")),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("store_product_id", sa.Uuid(), sa.ForeignKey("store_products.id", ondelete="SET NULL")),
        sa.Column("requested_url", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(24), nullable=False, server_default="running"),
        sa.Column("http_status", sa.Integer()),
        sa.Column("parser_version", sa.String(80)),
        sa.Column("response_sha256", sa.String(64)),
        sa.Column("extracted_fields", sa.JSON()),
        sa.Column("error_code", sa.String(100)),
        sa.Column("error_detail", sa.Text()),
        sa.CheckConstraint(
            "status IN ('running','completed','partial','failed','rejected')",
            name="ck_extraction_runs_status",
        ),
        sa.CheckConstraint(
            "http_status IS NULL OR (http_status >= 100 AND http_status <= 599)",
            name="ck_extraction_runs_http_status_range",
        ),
    )
    op.create_index("ix_extraction_runs_store_started_at", "extraction_runs", ["store_id", "started_at"])
    op.create_index("ix_extraction_runs_store_product_started_at", "extraction_runs", ["store_product_id", "started_at"])
    op.create_index("ix_extraction_runs_ingestion_run_id", "extraction_runs", ["ingestion_run_id"])
