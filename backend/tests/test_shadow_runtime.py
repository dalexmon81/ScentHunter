"""Unit tests for the non-network Phase 11 search-output adapters."""
from __future__ import annotations

import unittest

from app.monitoring.shadow_runtime import (
    adapt_legacy_matcher_results,
    adapt_next_engine_shadow_results,
    adapt_postgres_catalog_result,
    compare_captured_search_outputs,
)


def catalog_payload():
    return {
        "results": [{
            "brand": "Dior",
            "name": "Sauvage Eau de Parfum",
            "concentration_group_key": "eau de parfum|0|0|0|0",
            "formats": [{"size_ml": 100, "variant_id": "variant-100"}],
            "variant_ids": ["variant-100"],
            "offers": [{
                "store": "Deloox BE",
                "url": "https://www.deloox.be/p/sauvage?utm_source=old",
                "product_url": "https://www.deloox.be/p/sauvage",
                "price": "79.95",
                "currency": "EUR",
                "availability": "in_stock",
                "size_ml": 100,
                "variant_id": "variant-100",
                "shipping_cost": "4.95",
                "captured_at": "2026-11-30T03:00:00+00:00",
            }],
        }]
    }


class ShadowRuntimeAdapterTests(unittest.TestCase):
    def test_postgres_search_expands_offers_to_canonical_variant_rows(self):
        adapted = adapt_postgres_catalog_result(catalog_payload())
        self.assertEqual(len(adapted["results"]), 1)
        result = adapted["results"][0]
        self.assertEqual(result["brand"], "Dior")
        self.assertEqual(result["concentration"], "eau de parfum|0|0|0|0")
        self.assertEqual(result["size_ml"], 100)
        self.assertEqual(result["offers"][0]["shipping_cost"], "4.95")
        self.assertEqual(result["offers"][0]["url"], "https://www.deloox.be/p/sauvage")

    def test_postgres_adapter_fails_closed_when_variant_identity_is_incomplete(self):
        payload = catalog_payload()
        payload["results"][0]["offers"][0].pop("variant_id")
        with self.assertRaisesRegex(ValueError, "variant_id"):
            adapt_postgres_catalog_result(payload)

    def test_legacy_adapter_does_not_guess_missing_concentration(self):
        rows = [{
            "store": "Deloox BE",
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage",
            "shipping_cost": "4.95",
        }]
        matches = [{
            "canonical_name": "Sauvage",
            "brand": "Dior",
            "product_identity": "sauvage-id",
            "variant_id": "variant-100",
            "size_ml": 100,
        }]
        adapted = adapt_legacy_matcher_results(rows, matches)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "missing_concentration",
        )

    def test_legacy_adapter_preserves_external_product_identity(self):
        rows = [{
            "store": "Deloox BE",
            "name": "Sauvage",
            "brand": "Dior",
            "concentration": "Eau de Parfum",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage",
            "shipping_cost": None,
            "sku": "external-100",
        }]
        matches = [{
            "canonical_name": "Sauvage",
            "brand": "Dior",
            "product_identity": "sauvage-id",
            "variant_id": "variant-100",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
        }]
        adapted = adapt_legacy_matcher_results(rows, matches)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(
            adapted["results"][0]["offers"][0]["external_product_id"],
            "external-100",
        )

    def test_next_engine_serializer_gap_is_reported_not_filled(self):
        adapted = adapt_next_engine_shadow_results({
            "retailers": [{
                "retailer": "Deloox BE",
                "groups": [{
                    "canonical_product_id": "p1",
                    "canonical_variant_id": "v1",
                    "canonical_brand": "Dior",
                    "canonical_name": "Sauvage",
                    "offers": [{
                        "retailer": "Deloox BE",
                        "price": "79.95",
                        "currency": "EUR",
                        "availability": "in_stock",
                        "product_url": "https://www.deloox.be/p/sauvage",
                    }],
                }],
            }]
        })
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "next_engine_serializer_missing_size_and_concentration",
        )

    def test_comparator_wrapper_uses_existing_offline_comparator(self):
        snapshot = {
            "results": [{
                "brand": "Dior",
                "name": "Sauvage",
                "concentration": "EDP",
                "size_ml": 100,
                "format": "standard",
                "offers": [{
                    "store": "Deloox BE",
                    "url": "https://www.deloox.be/p/sauvage",
                    "price": "79.95",
                    "currency": "EUR",
                    "availability": "in_stock",
                    "shipping_cost": "4.95",
                }],
            }]
        }
        result = compare_captured_search_outputs(snapshot, snapshot)
        self.assertTrue(result["comparison"]["exact_parity"])
        self.assertTrue(result["comparable"])
        self.assertFalse(result["side_effects"])


if __name__ == "__main__":
    unittest.main()
