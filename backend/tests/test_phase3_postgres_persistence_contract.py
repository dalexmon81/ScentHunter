"""Phase 3 PostgreSQL persistence contract on disposable CI database."""
from __future__ import annotations

import os
import unittest
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session

from app.models import (
    Base, Brand, Fragrance, ProductVariant, Store, IngestionRaw,
    Offer, PriceHistory, MatchAudit,
)
from app.offers.persistence import (
    PromotionRejected, stage_raw_offer, record_match, promote_offer,
)


DATABASE_URL = os.environ.get("SCENTHUNTER_TEST_POSTGRES_URL", "")


@unittest.skipUnless(
    DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://")),
    "requires the disposable PostgreSQL service from Phase 2 CI",
)
class TestPhase3PostgreSQLPersistenceContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(DATABASE_URL, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "engine"):
            cls.engine.dispose()

    def test_every_model_foreign_key_matches_postgresql_schema(self):
        inspector = inspect(self.engine)
        for table_name, table in Base.metadata.tables.items():
            expected = {
                (fk.parent.name, fk.column.table.name, fk.column.name)
                for fk in table.foreign_keys
            }
            actual = set()
            for constraint in inspector.get_foreign_keys(table_name):
                local_columns = constraint.get("constrained_columns") or []
                remote_columns = constraint.get("referred_columns") or []
                remote_table = constraint.get("referred_table")
                actual.update(
                    (local, remote_table, remote)
                    for local, remote in zip(local_columns, remote_columns)
                )
            self.assertEqual(
                actual, expected,
                f"PostgreSQL foreign-key graph differs from SQLAlchemy metadata for {table_name}",
            )

    def test_shared_offer_persistence_handles_incomplete_data_errors_and_repeats(self):
        with self.engine.connect() as connection:
            outer = connection.begin()
            session = Session(bind=connection)
            try:
                suffix = uuid4().hex
                brand = Brand(
                    name="Phase 3 Persistence Brand",
                    slug="phase3-brand-" + suffix,
                    normalized_name="phase3-brand-" + suffix,
                )
                session.add(brand)
                session.flush()
                fragrance = Fragrance(
                    brand_id=brand.id,
                    name="Phase 3 Persistence Fragrance",
                    slug="phase3-fragrance-" + suffix,
                )
                session.add(fragrance)
                session.flush()
                variant = ProductVariant(
                    fragrance_id=fragrance.id,
                    concentration="Eau de Parfum",
                    size_ml=100,
                    canonical_key="phase3|" + suffix,
                )
                store = Store(
                    name="Phase 3 Persistence Store",
                    slug="phase3-store-" + suffix,
                    domain="phase3.invalid",
                    country="FR",
                    currency="EUR",
                    status="active",
                )
                session.add_all([variant, store])
                session.flush()

                with self.assertRaises(TypeError):
                    stage_raw_offer(
                        session, store_id=store.id, raw_payload=["not", "a", "dict"],
                    )
                with self.assertRaises(ValueError):
                    stage_raw_offer(
                        session, store_id=uuid4(), raw_payload={},
                    )

                unresolved_id = stage_raw_offer(
                    session, store_id=store.id, raw_payload={"title": "Unknown item"},
                    external_product_id="UNKNOWN-" + suffix,
                )
                self.assertEqual(
                    record_match(
                        session, ingestion_raw_id=unresolved_id,
                        product_variant_id=None, method="canonical_no_match",
                        reason="no_canonical_variant_match",
                    ),
                    "unmatched",
                )
                with self.assertRaises(PromotionRejected):
                    promote_offer(
                        session, ingestion_raw_id=unresolved_id,
                        price=Decimal("10.00"), currency="EUR",
                        url="https://phase3.invalid/unknown",
                        availability="in_stock", source="phase3-test",
                    )

                invalid_cases = (
                    {"price": Decimal("0")},
                    {"currency": "eur"},
                    {"url": "file:///tmp/not-http"},
                    {"availability": "unknown"},
                )
                for index, changes in enumerate(invalid_cases):
                    raw_id = stage_raw_offer(
                        session, store_id=store.id,
                        raw_payload={"title": "Incomplete observation"},
                        external_product_id=f"INVALID-{suffix}-{index}",
                    )
                    record_match(
                        session, ingestion_raw_id=raw_id,
                        product_variant_id=variant.id, method="deterministic_variant",
                    )
                    values = {
                        "price": Decimal("19.90"),
                        "currency": "EUR",
                        "url": f"https://phase3.invalid/item-{index}",
                        "availability": "in_stock",
                        "source": "phase3-test",
                    }
                    values.update(changes)
                    with self.assertRaises(PromotionRejected):
                        promote_offer(session, ingestion_raw_id=raw_id, **values)

                first_raw = stage_raw_offer(
                    session, store_id=store.id, raw_payload={"title": "Same SKU"},
                    external_product_id="SKU-A-" + suffix,
                )
                record_match(
                    session, ingestion_raw_id=first_raw,
                    product_variant_id=variant.id, method="deterministic_variant",
                )
                first_offer = promote_offer(
                    session, ingestion_raw_id=first_raw,
                    price=Decimal("89.90"), currency="EUR",
                    url="https://phase3.invalid/sku-a",
                    availability="in_stock", source="phase3-test",
                )

                repeated_raw = stage_raw_offer(
                    session, store_id=store.id, raw_payload={"title": "Same SKU refreshed"},
                    external_product_id="SKU-A-" + suffix,
                )
                record_match(
                    session, ingestion_raw_id=repeated_raw,
                    product_variant_id=variant.id, method="deterministic_variant",
                )
                repeated_offer = promote_offer(
                    session, ingestion_raw_id=repeated_raw,
                    price=Decimal("88.90"), currency="EUR",
                    url="https://phase3.invalid/sku-a",
                    availability="in_stock", source="phase3-test",
                )
                self.assertEqual(first_offer, repeated_offer)

                distinct_raw = stage_raw_offer(
                    session, store_id=store.id, raw_payload={"title": "Different SKU"},
                    external_product_id="SKU-B-" + suffix,
                )
                record_match(
                    session, ingestion_raw_id=distinct_raw,
                    product_variant_id=variant.id, method="deterministic_variant",
                )
                distinct_offer = promote_offer(
                    session, ingestion_raw_id=distinct_raw,
                    price=Decimal("89.90"), currency="EUR",
                    url="https://phase3.invalid/sku-b",
                    availability="in_stock", source="phase3-test",
                )
                self.assertNotEqual(first_offer, distinct_offer)

                self.assertEqual(
                    session.scalar(
                        select(func.count()).select_from(Offer).where(Offer.store_id == store.id)
                    ), 2,
                )
                self.assertEqual(
                    session.scalar(
                        select(func.count()).select_from(PriceHistory).join(
                            Offer, PriceHistory.offer_id == Offer.id
                        ).where(Offer.store_id == store.id)
                    ), 3,
                )
                self.assertEqual(
                    session.scalar(
                        select(func.count()).select_from(MatchAudit).join(
                            Offer, MatchAudit.offer_id == Offer.id
                        ).where(Offer.store_id == store.id)
                    ), 3,
                )
                first = session.get(Offer, first_offer)
                repeated_observation = session.get(IngestionRaw, repeated_raw)
                self.assertEqual(first.price, Decimal("88.90"))
                self.assertEqual(first.store_product_id, repeated_observation.store_product_id)
                self.assertEqual(first.product_variant_id, variant.id)
            finally:
                session.close()
                if outer.is_active:
                    outer.rollback()
