"""Add PostgreSQL trigram indexes for catalog search."""

from alembic import op


revision = "0008_catalog_search_trgm"
down_revision = "0007_catalog_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite remains the unit-test backend for the catalog layer. The public
    # search runtime is PostgreSQL-only, so install the PostgreSQL accelerator
    # only on the production-compatible dialect.
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_brands_name_trgm "
        "ON brands USING gin (lower(name) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_fragrances_name_trgm "
        "ON fragrances USING gin (lower(name) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_variants_concentration_trgm "
        "ON product_variants USING gin (lower(concentration) gin_trgm_ops)"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS ix_product_variants_concentration_trgm")
    op.execute("DROP INDEX IF EXISTS ix_fragrances_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_brands_name_trgm")
    # Keep pg_trgm installed: another schema object may use the shared extension.
