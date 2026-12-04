from __future__ import annotations

import unittest
from decimal import Decimal

from app.offers.contracts import RetailerOffer, decimal_or_none
from app.offers.normalization import normalize_offer, normalize_offers


class OfferNormalizationBoundaryTests(unittest.TestCase):
    def test_legacy_contract_and_normalizer_are_reexports(self):
        from scenthunter_next_engine.models import (
            RetailerOffer as LegacyRetailerOffer,
            decimal_or_none as legacy_decimal_or_none,
        )
        from scenthunter_next_engine.offer_normalizer import (
            normalize_offer as legacy_normalize_offer,
            normalize_offers as legacy_normalize_offers,
        )
        self.assertIs(LegacyRetailerOffer, RetailerOffer)
        self.assertIs(legacy_decimal_or_none, decimal_or_none)
        self.assertIs(legacy_normalize_offer, normalize_offer)
        self.assertIs(legacy_normalize_offers, normalize_offers)

    def test_normalizes_source_record_without_mutating_it(self):
        raw = {
            "title": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://shop.example/sauvage",
        }
        original = dict(raw)
        result = normalize_offer(raw, retailer="fixture")
        self.assertIsInstance(result, RetailerOffer)
        self.assertEqual(result.raw_name, raw["title"])
        self.assertEqual(result.price, Decimal("89.90"))
        self.assertEqual(result.currency, "EUR")
        self.assertEqual(raw, original)

    def test_gtin_is_not_used_as_retailer_product_id(self):
        result = normalize_offer(
            {
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "gtin": "3348901368247",
            },
            retailer="fixture",
        )
        self.assertIsNone(result.retailer_product_id)
        self.assertEqual(result.gtin_raw, "3348901368247")
        self.assertEqual(result.gtin_normalized, "3348901368247")
        self.assertEqual(result.gtin_validation_reason, "valid_gs1_gtin")

    def test_retailer_sku_and_gtin_are_separate_and_preserve_source(self):
        result = normalize_offer(
            {
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "sku": "  AbC-0007 ",
                "ean": "3 348901 368247",
            },
            retailer="fixture",
        )
        self.assertEqual(result.retailer_product_id, "AbC-0007")
        self.assertEqual(result.gtin_raw, "3 348901 368247")
        self.assertEqual(result.gtin_normalized, "3348901368247")

    def test_conflicting_gtin_and_ean_values_are_not_collapsed(self):
        result = normalize_offer(
            {
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "sku": "SKU-1",
                "gtin": "3348901368247",
                "ean": "3348901368254",
            },
            retailer="fixture",
        )
        self.assertEqual(result.retailer_product_id, "SKU-1")
        self.assertIsNone(result.gtin_normalized)
        self.assertEqual(result.gtin_validation_reason, "conflicting_gtin_values")

    def test_invalid_gtin_is_retained_as_unverified_evidence_not_id(self):
        result = normalize_offer(
            {
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "gtin": "3348901368248",
            },
            retailer="fixture",
        )
        self.assertIsNone(result.retailer_product_id)
        self.assertEqual(result.gtin_raw, "3348901368248")
        self.assertIsNone(result.gtin_normalized)
        self.assertEqual(result.gtin_validation_reason, "invalid_gtin_check_digit")

    def test_batch_normalization_reports_invalid_rows(self):
        offers, rejected = normalize_offers(
            [{"title": "Sauvage"}, {"price": "12.00"}],
            retailer="fixture",
        )
        self.assertEqual(len(offers), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["index"], 1)


    def test_barcode_aliases_are_normalized_as_gtin_not_retailer_ids(self):
        for field in ("barcode", "barcode_number"):
            with self.subTest(field=field):
                result = normalize_offer(
                    {
                        "title": "Dior Sauvage Eau de Parfum 100 ml",
                        field: "3 348901 368247",
                    },
                    retailer="fixture",
                )
                self.assertIsNone(result.retailer_product_id)
                self.assertEqual(result.gtin_normalized, "3348901368247")
                self.assertEqual(result.gtin_validation_reason, "valid_gs1_gtin")



if __name__ == "__main__":
    unittest.main()
