"""Fase 0 automation state + outcome ledger.

automation_state: persistent rotation cursors / retailer cooldowns, so the
scheduled discovery/fill-holes cycle resumes after restart instead of
retrying the same first targets (proven failure 11-12 Dec 2026).
automation_ledger: one row per cycle and per daily diagnosis, so coverage
progress and pending reasons are readable without digging through logs.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0009_automation_state"
down_revision = "0008_remove_dead_run_tables"
branch_labels = None
depends_on = None


def upgrade():
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "automation_state" not in existing:
        op.create_table(
            "automation_state",
            sa.Column("key", sa.String(120), primary_key=True),
            sa.Column("value", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.func.now()),
        )
    if "automation_ledger" not in existing:
        op.create_table(
            "automation_ledger",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("kind", sa.String(40), nullable=False),
            sa.Column("detail", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.func.now()),
        )
        op.create_index("ix_automation_ledger_kind_created_at",
                        "automation_ledger", ["kind", "created_at"])


def downgrade():
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "automation_ledger" in existing:
        op.drop_index("ix_automation_ledger_kind_created_at",
                      table_name="automation_ledger")
        op.drop_table("automation_ledger")
    if "automation_state" in existing:
        op.drop_table("automation_state")
