from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import Base, Brand, Fragrance, IngestionRaw, ProductVariant, Store, StoreProduct
from app.repositories.store_products import upsert_store_product


class StoreProductRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = Store(
            name="Notino.fr", slug="notino-fr", domain="notino.fr",
            country="FR", currency="EUR", status="active",
        )
        self.session.add(self.store)
        self.session.flush()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_create_retailer_identity_without_canonical_variant(self):
        observed = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        row = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-123",
            canonical_url="https://www.notino.fr/p/123",
            raw_title="Example Eau de Parfum 100 ml",
            observed_at=observed,
        )
        self.assertEqual(row.external_product_id, "api-sh-123")
        self.assertIsNone(row.product_variant_id)
        self.assertEqual(row.status, "discovered")
        self.assertEqual(row.first_seen_at.replace(tzinfo=timezone.utc), observed)
        self.assertEqual(row.last_seen_at.replace(tzinfo=timezone.utc), observed)

    def test_repeated_observation_updates_existing_identity_and_last_seen(self):
        first = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        second = first + timedelta(hours=2)
        row1 = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-123", raw_title="Old title",
            observed_at=first,
        )
        row2 = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-123", raw_title="New title",
            canonical_url="https://www.notino.fr/p/123",
            observed_at=second,
        )
        self.assertEqual(row1.id, row2.id)
        self.assertEqual(row2.first_seen_at.replace(tzinfo=timezone.utc), first)
        self.assertEqual(row2.last_seen_at.replace(tzinfo=timezone.utc), second)
        self.assertEqual(row2.raw_title, "New title")
        self.assertEqual(self.session.scalar(
            select(__import__("sqlalchemy").func.count()).select_from(StoreProduct)
        ), 1)

    def test_discovery_observation_does_not_downgrade_active_product(self):
        row = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-active", status="active",
        )
        updated = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-active", status="discovered",
        )
        self.assertEqual(updated.id, row.id)
        self.assertEqual(updated.status, "active")

    def test_discovery_preserves_all_established_lifecycle_states(self):
        for status in ("active", "inactive", "unavailable", "quarantined", "unresolved"):
            with self.subTest(status=status):
                external_id = f"api-sh-preserve-{status}"
                row = upsert_store_product(
                    self.session, store_id=self.store.id,
                    external_product_id=external_id, status=status,
                )
                observed = upsert_store_product(
                    self.session, store_id=self.store.id,
                    external_product_id=external_id,
                )
                self.assertEqual(observed.id, row.id)
                self.assertEqual(observed.status, status)

    def test_explicit_lifecycle_status_can_update_active_product(self):
        row = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-lifecycle", status="active",
        )
        for status in ("inactive", "unavailable", "quarantined", "unresolved"):
            with self.subTest(status=status):
                updated = upsert_store_product(
                    self.session, store_id=self.store.id,
                    external_product_id="api-sh-lifecycle", status=status,
                )
                self.assertEqual(updated.id, row.id)
                self.assertEqual(updated.status, status)

    def test_older_observation_does_not_move_last_seen_backwards(self):
        now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        earlier = now - timedelta(days=1)
        row = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-123", observed_at=now,
        )
        upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-123", raw_title="Late arrival",
            observed_at=earlier,
        )
        self.assertEqual(row.last_seen_at.replace(tzinfo=timezone.utc), now)
        self.assertEqual(row.first_seen_at.replace(tzinfo=timezone.utc), now)

    def test_invalid_identity_and_naive_timestamp_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "external_product_id"):
            upsert_store_product(
                self.session, store_id=self.store.id, external_product_id=" "
            )
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            upsert_store_product(
                self.session, store_id=self.store.id,
                external_product_id="api-sh-124",
                observed_at=datetime(2026, 12, 2),
            )

    def test_unknown_store_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown store_id"):
            upsert_store_product(
                self.session, store_id=uuid4(), external_product_id="api-sh-125"
            )


    def test_missing_variant_observation_preserves_existing_canonical_link(self):
        brand = Brand(name="Test Brand", slug="test-brand", normalized_name="test brand")
        self.session.add(brand)
        self.session.flush()
        fragrance = Fragrance(brand_id=brand.id, name="Test Fragrance", slug="test-fragrance")
        self.session.add(fragrance)
        self.session.flush()
        variant = ProductVariant(
            fragrance_id=fragrance.id,
            concentration="EDP",
            size_ml=100,
            canonical_key="test-brand:test-fragrance:edp:100ml",
        )
        self.session.add(variant)
        self.session.flush()

        first = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="retailer-item-with-verified-match",
            product_variant_id=variant.id,
            status="active",
        )
        repeated = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="retailer-item-with-verified-match",
            raw_title="Updated retailer title",
        )

        self.assertEqual(repeated.id, first.id)
        self.assertEqual(repeated.product_variant_id, variant.id)
        self.assertEqual(repeated.status, "active")
        self.assertEqual(repeated.raw_title, "Updated retailer title")

    def test_ingestion_raw_can_link_to_store_product(self):
        product = upsert_store_product(
            self.session, store_id=self.store.id,
            external_product_id="api-sh-126",
        )
        raw = IngestionRaw(
            store_id=self.store.id,
            raw_payload={"external_product_id": "api-sh-126"},
            external_product_id="api-sh-126",
            store_product_id=product.id,
            status="pending",
        )
        self.session.add(raw)
        self.session.flush()
        self.assertEqual(raw.store_product_id, product.id)


if __name__ == "__main__":
    unittest.main()
