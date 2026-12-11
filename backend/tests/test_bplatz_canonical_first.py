from __future__ import annotations

import unittest
from unittest.mock import Mock

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Brand, Fragrance, Offer, PriceHistory, ProductVariant, Store
from app.offers.bplatz_adapter import persist_bplatz_record


class BplatzCanonicalFirstTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = Store(
            name="Bplatz", slug="bplatz", country="FR",
            currency="EUR", status="active",
        )
        self.session.add(self.store)
        self.session.flush()
        self.brand = Brand(name="Dior", slug="dior", normalized_name="dior")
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

    def test_bplatz_promotes_using_database_canonical_match_without_legacy_fallback(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        result = persist_bplatz_record(
            self.session,
            store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "brand": "Dior",
                "sku": "BPL-0001",
                "size_ml": 100,
                "price": "89.90",
                "currency": "EUR",
                "availability": "in_stock",
                "product_url": "https://bplatz.de/products/bpl-0001",
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "promoted")
        self.assertEqual(result.fragrance_id, self.fragrance.id)
        self.assertEqual(result.product_variant_id, self.variant.id)
        self.assertIsNotNone(result.offer_id)
        matcher.match.assert_not_called()


    def test_repeated_refresh_updates_one_offer_and_appends_price_history(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        record = {
            "title": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "sku": "BPL-REFRESH-001",
            "size_ml": 100,
            "currency": "EUR",
            "availability": "in_stock",
            "product_url": "https://bplatz.de/products/bpl-refresh-001",
        }
        first = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={**record, "price": "89.90"}, matcher=matcher,
        )
        second = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={**record, "price": "84.90"}, matcher=matcher,
        )
        self.assertEqual(first.status, "promoted")
        self.assertEqual(second.status, "promoted")
        self.assertEqual(first.offer_id, second.offer_id)
        self.assertEqual(self.session.query(Offer).filter_by(
            store_id=self.store.id, external_product_id="BPL-REFRESH-001",
        ).count(), 1)
        offer = self.session.get(Offer, first.offer_id)
        self.assertEqual(str(offer.price), "84.90")
        self.assertEqual(self.session.query(PriceHistory).filter_by(
            offer_id=first.offer_id,
        ).count(), 2)
        matcher.match.assert_not_called()

    def test_bplatz_uses_product_url_as_store_identity_when_sku_is_missing(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        url = "https://bplatz.de/products/dior-sauvage-edp-100ml"
        result = persist_bplatz_record(
            self.session,
            store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "brand": "Dior",
                "size_ml": 100,
                "price": "89.90",
                "currency": "EUR",
                "availability": "in_stock",
                "product_url": url,
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "promoted")
        from app.models import IngestionRaw, StoreProduct
        raw = self.session.get(IngestionRaw, result.ingestion_raw_id)
        self.assertEqual(raw.external_product_id, url)
        self.assertIsNotNone(raw.store_product_id)
        product = self.session.get(StoreProduct, raw.store_product_id)
        self.assertEqual(product.external_product_id, url)
        matcher.match.assert_not_called()

    def test_long_product_url_uses_stable_bounded_store_identity(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        long_path = "x" * 300
        url = "https://bplatz.de/products/" + long_path
        result = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "brand": "Dior", "size_ml": 100, "price": "89.90",
                "currency": "EUR", "availability": "in_stock",
                "product_url": url,
            },
            matcher=matcher,
        )
        from app.models import IngestionRaw, StoreProduct
        raw = self.session.get(IngestionRaw, result.ingestion_raw_id)
        product = self.session.get(StoreProduct, raw.store_product_id)
        self.assertEqual(result.status, "promoted")
        self.assertLessEqual(len(raw.external_product_id), 240)
        self.assertEqual(raw.external_product_id, product.external_product_id)
        self.assertTrue(raw.external_product_id.startswith("bplatz:url:sha256:"))
        self.assertEqual(product.canonical_url, url)
        matcher.match.assert_not_called()

    def test_distinct_retailer_urls_keep_distinct_store_products_for_same_variant(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        base = {
            "title": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior", "size_ml": 100, "price": "89.90",
            "currency": "EUR", "availability": "in_stock",
        }
        first_url = "https://bplatz.de/products/dior-sauvage-edp-100ml"
        second_url = "https://bplatz.de/products/dior-sauvage-edp-100ml-special"
        first = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={**base, "product_url": first_url}, matcher=matcher,
        )
        second = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={**base, "product_url": second_url}, matcher=matcher,
        )
        from app.models import IngestionRaw, StoreProduct
        first_raw = self.session.get(IngestionRaw, first.ingestion_raw_id)
        second_raw = self.session.get(IngestionRaw, second.ingestion_raw_id)
        first_product = self.session.get(StoreProduct, first_raw.store_product_id)
        second_product = self.session.get(StoreProduct, second_raw.store_product_id)
        self.assertEqual(first.status, "promoted")
        self.assertEqual(second.status, "promoted")
        self.assertNotEqual(first_product.id, second_product.id)
        self.assertNotEqual(first_product.external_product_id, second_product.external_product_id)
        self.assertEqual(first_product.product_variant_id, self.variant.id)
        self.assertEqual(second_product.product_variant_id, self.variant.id)
        matcher.match.assert_not_called()

    def test_bplatz_multipack_is_quarantined_before_legacy_fallback(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("ambiguous pack must not fall back")
        result = persist_bplatz_record(
            self.session,
            store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 2 x 50 ml",
                "brand": "Dior",
                "sku": "BPL-PACK-2",
                "size_ml": 50,
                "price": "89.90",
                "currency": "EUR",
                "availability": "in_stock",
                "product_url": "https://bplatz.de/products/bpl-pack-2",
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.reason, "multi_pack_requires_distinct_variant")
        matcher.match.assert_not_called()


    def test_bplatz_does_not_promote_when_currency_is_only_a_default(self):
        matcher = Mock()
        result = persist_bplatz_record(
            self.session,
            store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "brand": "Dior",
                "sku": "BPL-NO-CURRENCY",
                "size_ml": 100,
                "price": "89.90",
                "availability": "in_stock",
                "product_url": "https://bplatz.de/products/bpl-no-currency",
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "matched")
        self.assertEqual(result.reason, "currency_not_explicit_in_source")
        self.assertIsNone(result.offer_id)
        matcher.match.assert_not_called()



if __name__ == "__main__":
    unittest.main()
