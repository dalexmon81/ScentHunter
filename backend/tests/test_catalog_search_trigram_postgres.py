from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models import Brand, Fragrance, IngestionRaw, MatchAudit, Offer, ProductVariant, Store
from app.search.catalog import search_catalog


DATABASE_URL = os.environ.get("SCENTHUNTER_TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="requires disposable PostgreSQL with pg_trgm migration",
)


def test_pg_trgm_extension_and_catalog_indexes_are_installed():
    engine = create_engine(DATABASE_URL)
    try:
        with engine.connect() as connection:
            extension = connection.execute(text(
                "SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm'"
            )).scalar_one()
            indexes = set(connection.execute(text(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
            )).scalars())
            assert extension == 1
            assert {
                "ix_brands_name_trgm",
                "ix_fragrances_name_trgm",
                "ix_product_variants_concentration_trgm",
            }.issubset(indexes)

            connection.execute(text("SET enable_seqscan = off"))
            plan = " ".join(connection.execute(text(
                "EXPLAIN SELECT id FROM fragrances WHERE lower(name) LIKE '%sauvage%'"
            )).scalars())
            assert "ix_fragrances_name_trgm" in plan
    finally:
        engine.dispose()


def test_catalog_search_recovers_single_character_fragrance_typo():
    engine = create_engine(DATABASE_URL)
    brand_id, fragrance_id, variant_id, store_id, raw_id, offer_id, audit_id = [
        uuid4() for _ in range(7)
    ]
    suffix = uuid4().hex
    now = datetime.now(timezone.utc)
    try:
        with Session(engine) as session, session.begin():
            brand = Brand(
                id=brand_id, name="Dior", slug="dior-" + suffix,
                normalized_name="dior",
            )
            session.add(brand)
            session.flush()
            fragrance = Fragrance(
                id=fragrance_id, brand_id=brand.id,
                name="Sauvage", slug="sauvage-" + suffix,
            )
            session.add(fragrance)
            session.flush()
            variant = ProductVariant(
                id=variant_id,
                fragrance_id=fragrance.id,
                concentration="Eau de Parfum",
                size_ml=100,
                is_tester=False,
                is_refill=False,
                is_gift_set=False,
                is_mini=False,
                canonical_key="dior|sauvage|edp|100|regular|standard|single|standard",
            )
            store = Store(
                id=store_id, name="Trigram CI Store",
                slug="trigram-ci-" + suffix, domain="trigram-ci.test",
                country="BE", currency="EUR", status="active",
            )
            session.add_all([variant, store])
            session.flush()
            raw = IngestionRaw(
                id=raw_id, store_id=store.id,
                raw_payload={"currency_explicit": True},
                status="promoted", product_variant_id=variant.id,
            )
            session.add(raw)
            session.flush()
            offer = Offer(
                id=offer_id, ingestion_raw_id=raw.id, store_id=store.id,
                product_variant_id=variant.id, external_product_id="sku-" + suffix,
                url="https://trigram-ci.test/sauvage-100",
                price=Decimal("89.90"), currency="EUR", availability="in_stock",
                source="pg-trgm-ci", confidence=Decimal("0.950"),
                captured_at=now, status="active",
            )
            session.add(offer)
            session.flush()
            session.add(MatchAudit(
                id=audit_id, offer_id=offer.id,
                product_variant_id=variant.id,
                method="trigram-ci", confidence=Decimal("0.950"),
            ))
            session.flush()

            result = search_catalog(
                session, "Dior Sauvagee EDP 100 ml", now=now
            )
            assert result["count"] == 1, result
            assert result["offer_count"] == 1
            assert result["results"][0]["brand"] == "Dior"
            assert "Sauvage" in result["results"][0]["name"]
    finally:
        engine.dispose()
