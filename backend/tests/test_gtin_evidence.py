from __future__ import annotations

import unittest
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Brand, Fragrance, ProductVariant, ProductVariantGtin
from app.matching.gtin_evidence import record_gtin_observation


class GtinEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.brand = Brand(
            name="Dior", slug="dior", normalized_name="dior",
        )
        self.session.add(self.brand)
        self.session.flush()
        self.fragrance = Fragrance(
            brand_id=self.brand.id, name="Sauvage", slug="sauvage",
        )
        self.session.add(self.fragrance)
        self.session.flush()
        self.variant = ProductVariant(
            fragrance_id=self.fragrance.id, concentration="EDP", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False, is_mini=False,
            canonical_key="dior|sauvage|edp|100|regular|standard|single|standard",
        )
        self.session.add(self.variant)
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_retailer_gtin_is_recorded_as_pending_with_raw_provenance(self):
        row = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3 348901 368247", source="notino",
            market="FR", retailer_product_id="SKU-001",
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.gtin, "3348901368247")
        self.assertEqual(row.normalized_gtin, "3348901368247")
        self.assertEqual(row.source, "notino")
        self.assertEqual(row.market, "FR")
        self.assertEqual(row.verification_status, "pending")
        self.assertFalse(row.is_primary)
        self.assertEqual(row.evidence["source_value"], "3 348901 368247")
        self.assertEqual(row.evidence["retailer_product_id"], "SKU-001")
        self.assertEqual(row.evidence["observations"][0]["source"], "notino")

    def test_repeated_observation_does_not_duplicate_gtin_evidence(self):
        first = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3348901368247", source="notino", market="FR",
        )
        second = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3348901368247", source="notino", market="FR",
        )
        self.assertEqual(first.id, second.id)
        self.assertEqual(self.session.query(ProductVariantGtin).count(), 1)
        self.assertEqual(len(first.evidence["observations"]), 1)

    def test_existing_legacy_evidence_keeps_status_and_appends_retailer_provenance(self):
        existing = ProductVariantGtin(
            product_variant_id=self.variant.id, gtin="3348901368247",
            normalized_gtin="3348901368247", source="product_catalog.json",
            verification_status="legacy", is_primary=True,
            evidence={"source_file": "product_catalog.json"},
        )
        self.session.add(existing)
        self.session.flush()
        row = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3348901368247", source="notino", market="FR",
            retailer_product_id="SKU-42",
        )
        self.assertEqual(row.verification_status, "legacy")
        self.assertEqual(row.source, "product_catalog.json")
        self.assertEqual(row.evidence["source_file"], "product_catalog.json")
        self.assertEqual(row.evidence["observations"][0]["source"], "notino")

    def test_invalid_gtin_is_not_persisted(self):
        row = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3348901368248", source="notino", market="FR",
        )
        self.assertIsNone(row)
        self.assertEqual(self.session.query(ProductVariantGtin).count(), 0)

    def test_gtin_already_owned_by_another_variant_is_not_reassigned(self):
        other_variant = ProductVariant(
            fragrance_id=self.fragrance.id, concentration="EDT", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False, is_mini=False,
            canonical_key="dior|sauvage|edt|100|regular|standard|single|standard",
            gtin="3348901368247",
        )
        self.session.add(other_variant)
        self.session.flush()
        row = record_gtin_observation(
            self.session, product_variant_id=self.variant.id,
            value="3348901368247", source="notino", market="FR",
        )
        self.assertIsNone(row)
        self.assertEqual(self.session.query(ProductVariantGtin).count(), 0)


if __name__ == "__main__":
    unittest.main()
