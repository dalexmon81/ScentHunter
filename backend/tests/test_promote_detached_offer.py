"""Re-promotion after a controlled detach (Passo 3, 2026-12-11).

A detached offer keeps its row with status='inactive' and
product_variant_id=NULL. The corrective re-fetch must be able to
promote that same row onto the correct variant, while a different
non-NULL variant must still reject.
"""
from __future__ import annotations

import unittest
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Brand, Fragrance, Offer, ProductVariant, Store
from app.offers.persistence import (
    PromotionRejected, promote_offer, record_match, stage_raw_offer,
)


class PromoteDetachedOfferTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        suffix = uuid4().hex
        brand = Brand(name="Azzaro", slug="azzaro-" + suffix,
                      normalized_name="azzaro-" + suffix)
        self.session.add(brand)
        self.session.flush()
        fragrance = Fragrance(
            brand_id=brand.id,
            name="The Most Wanted Eau de Parfum Intense",
            slug="tmw-edp-" + suffix,
        )
        self.session.add(fragrance)
        self.session.flush()
        self.variant = ProductVariant(
            fragrance_id=fragrance.id, concentration="Eau de Parfum",
            size_ml=50, canonical_key="tmw-edp-50|" + suffix,
        )
        self.other_variant = ProductVariant(
            fragrance_id=fragrance.id, concentration="Eau de Toilette Intense",
            size_ml=50, canonical_key="tmw-edt-50|" + suffix,
        )
        self.store = Store(
            name="Sabina", slug="sabina-es-" + suffix,
            domain="www.sabina.com", country="ES", currency="EUR",
            status="active",
        )
        self.session.add_all([self.variant, self.other_variant, self.store])
        self.session.flush()
        self.url = "https://www.sabina.com/es/perfumes-hombre/11526-x.html"

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def _matched_raw(self):
        raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={"title": "The Most Wanted Intense", "url": self.url},
            external_product_id=self.url,
        )
        record_match(
            self.session, ingestion_raw_id=raw_id,
            product_variant_id=self.variant.id, method="deterministic_variant",
        )
        return raw_id

    def _existing_offer(self, variant_id) -> Offer:
        offer = Offer(
            store_id=self.store.id, product_variant_id=variant_id,
            external_product_id=self.url, url=self.url,
            price=Decimal("54.10"), currency="EUR",
            availability="in_stock", source="sabina_legacy_scraper",
            status="inactive" if variant_id is None else "active",
        )
        self.session.add(offer)
        self.session.flush()
        return offer

    def test_detached_offer_can_be_repromoted_on_correct_variant(self):
        existing = self._existing_offer(None)
        offer_id = promote_offer(
            self.session, ingestion_raw_id=self._matched_raw(),
            price=Decimal("54.10"), currency="EUR", url=self.url,
            availability="in_stock", source="sabina_legacy_scraper",
        )
        self.assertEqual(offer_id, existing.id)
        self.assertEqual(existing.status, "active")
        self.assertEqual(existing.product_variant_id, self.variant.id)

    def test_different_linked_variant_still_rejects(self):
        self._existing_offer(self.other_variant.id)
        with self.assertRaises(PromotionRejected):
            promote_offer(
                self.session, ingestion_raw_id=self._matched_raw(),
                price=Decimal("54.10"), currency="EUR", url=self.url,
                availability="in_stock", source="sabina_legacy_scraper",
            )


if __name__ == "__main__":
    unittest.main()
