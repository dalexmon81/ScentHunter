"""Unit tests for the non-network Phase 11 search-output adapters."""
from __future__ import annotations

import unittest

from product_matcher import ProductMatcher
from app.monitoring.shadow_capture import capture_search_comparison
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
            "canonical_name": "Sauvage",
            "canonical_product_id": "fragrance-1",
            "concentration_group_key": "eau de parfum|0|0|0|0",
            "formats": [{"size_ml": 100, "variant_id": "variant-100", "variant_ids": ["variant-100"]}],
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
        self.assertEqual(result["concentration"], "eau de parfum")
        self.assertEqual(result["format"], "standard")
        self.assertEqual(result["size_ml"], 100)
        self.assertEqual(result["offers"][0]["shipping_cost"], "4.95")
        self.assertEqual(result["offers"][0]["url"], "https://www.deloox.be/p/sauvage")

    def test_postgres_adapter_does_not_merge_distinct_canonical_ids_with_same_display_identity(self):
        payload = catalog_payload()
        second = dict(payload["results"][0])
        second["canonical_product_id"] = "fragrance-duplicate"
        second["variant_ids"] = ["variant-duplicate"]
        second["formats"] = [{"size_ml": 100, "variant_id": "variant-duplicate"}]
        second["offers"] = [dict(payload["results"][0]["offers"][0], variant_id="variant-duplicate")]
        payload["results"].append(second)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "multiple_canonical_product_ids_for_comparison_identity",
        )

    def test_postgres_adapter_requires_canonical_product_identity(self):
        payload = catalog_payload()
        payload["results"][0].pop("canonical_product_id")
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "missing_canonical_product_id",
        )

    def test_postgres_adapter_does_not_treat_unspecified_concentration_as_identity(self):
        payload = catalog_payload()
        payload["results"][0]["concentration_group_key"] = "unspecified|0|0|0|0"
        payload["results"][0]["concentration"] = None
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "missing_concentration",
        )

    def test_postgres_adapter_isolates_offer_with_missing_variant_identity(self):
        payload = catalog_payload()
        payload["results"][0]["offers"][0].pop("variant_id")
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "offer.variant_id is missing",
        )

    def test_postgres_adapter_isolates_missing_size_and_preserves_valid_sibling(self):
        payload = catalog_payload()
        invalid = dict(payload["results"][0]["offers"][0])
        invalid.pop("size_ml")
        payload["results"][0]["offers"].append(invalid)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["results"][0]["offers"]), 1)
        self.assertEqual(len(adapted["uncomparable"]), 1)
        self.assertIn("offer.size_ml", adapted["uncomparable"][0]["reason"])

    def test_postgres_adapter_rejects_zero_size_without_discarding_valid_rows(self):
        payload = catalog_payload()
        invalid = dict(payload["results"][0]["offers"][0])
        invalid["size_ml"] = 0
        payload["results"][0]["offers"].append(invalid)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["results"][0]["offers"]), 1)
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "offer.size_ml must be greater than zero",
        )

    def test_postgres_adapter_rejects_variant_not_declared_by_canonical_group(self):
        payload = catalog_payload()
        payload["results"][0]["offers"][0]["variant_id"] = "foreign-variant"
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "offer.variant_id is not declared by product result",
        )

    def test_postgres_adapter_rejects_offer_size_that_belongs_to_another_variant(self):
        payload = catalog_payload()
        payload["results"][0]["variant_ids"].append("variant-50")
        payload["results"][0]["formats"].append({
            "size_ml": 50,
            "variant_id": "variant-50",
            "variant_ids": ["variant-50"],
        })
        payload["results"][0]["offers"][0]["variant_id"] = "variant-50"
        # The offer claims 100 ml, but this exact variant is declared as 50 ml.
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "offer.size_ml conflicts with declared variant size",
        )

    def test_postgres_adapter_rejects_offer_size_conflicting_with_declared_variant(self):
        payload = catalog_payload()
        payload["results"][0]["offers"][0]["size_ml"] = 50
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "offer.size_ml conflicts with declared product formats",
        )

    def test_postgres_adapter_preserves_valid_offer_when_sibling_has_wrong_variant(self):
        payload = catalog_payload()
        invalid = dict(payload["results"][0]["offers"][0])
        invalid["variant_id"] = "foreign-variant"
        payload["results"][0]["offers"].append(invalid)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["results"][0]["offers"]), 1)
        self.assertEqual(len(adapted["uncomparable"]), 1)

    def test_postgres_adapter_accepts_declared_same_size_variant_not_listed_as_format_representative(self):
        payload = catalog_payload()
        payload["results"][0]["variant_ids"].append("variant-100b")
        payload["results"][0]["formats"][0]["variant_ids"].append("variant-100b")
        alternate = dict(payload["results"][0]["offers"][0])
        alternate["variant_id"] = "variant-100b"
        alternate["url"] = "https://www.deloox.be/p/sauvage-alt"
        alternate["product_url"] = alternate["url"]
        payload["results"][0]["offers"].append(alternate)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["results"][0]["offers"]), 2)
        self.assertEqual(len(adapted["uncomparable"]), 0)
        comparison = compare_captured_search_outputs(adapted, adapted)
        self.assertTrue(comparison["comparison"]["exact_parity"])

    def test_postgres_adapter_reports_nullable_packaging_flags_as_uncomparable(self):
        payload = catalog_payload()
        payload["results"][0]["concentration_group_key"] = "edp|u|0|0|0"
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"],
            [{
                "index": 0,
                "canonical_product_id": "fragrance-1",
                "reason": "unknown_packaging_flags",
            }],
        )

    def test_postgres_adapter_keeps_comparable_groups_when_another_group_has_unknown_flags(self):
        payload = catalog_payload()
        unknown = dict(payload["results"][0])
        unknown["concentration_group_key"] = "edp|u|0|0|0"
        payload["results"].append(unknown)
        adapted = adapt_postgres_catalog_result(payload)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["uncomparable"]), 1)

    def test_legacy_invalid_offer_does_not_leave_empty_product_in_snapshot(self):
        rows = [{
            "store": "Deloox BE",
            "name": "Sauvage",
            "brand": "Dior",
            "concentration": "Eau de Parfum",
            "size_ml": 100,
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage",
        }]
        matches = [{
            "canonical_name": "Sauvage",
            "canonical_brand": "Dior",
            "product_identity": "sauvage-id",
            "variant_id": "variant-100",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
        }]
        adapted = adapt_legacy_matcher_results(rows, matches)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(len(adapted["uncomparable"]), 1)

    def test_legacy_adapter_rejects_matcher_concentration_conflicting_with_source(self):
        row = {
            "store": "Deloox BE",
            "name": "Sauvage Eau de Toilette 100 ml",
            "brand": "Dior",
            "concentration": "Eau de Toilette",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage-edt",
        }
        match = {
            "canonical_name": "Sauvage",
            "canonical_brand": "Dior",
            "product_identity": "sauvage-id",
            "variant_id": "sauvage-edp-100",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
        }
        adapted = adapt_legacy_matcher_results([row], [match])
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "matcher_source_metadata_conflict:concentration",
        )

    def test_legacy_adapter_rejects_matcher_size_conflicting_with_source(self):
        row = {
            "store": "Deloox BE",
            "name": "Sauvage Eau de Parfum 50 ml",
            "brand": "Dior",
            "concentration": "Eau de Parfum",
            "size_ml": 50,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage-50",
        }
        match = {
            "canonical_name": "Sauvage",
            "canonical_brand": "Dior",
            "product_identity": "sauvage-id",
            "variant_id": "sauvage-edp-100",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
        }
        adapted = adapt_legacy_matcher_results([row], [match])
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "matcher_source_metadata_conflict:size",
        )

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

    def test_legacy_adapter_does_not_merge_distinct_product_identities(self):
        base = {
            "store": "Deloox BE",
            "name": "Sauvage",
            "brand": "Dior",
            "concentration": "Eau de Parfum",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
        }
        rows = [
            {**base, "url": "https://www.deloox.be/p/sauvage-a"},
            {**base, "url": "https://www.deloox.be/p/sauvage-b"},
        ]
        matches = [
            {
                "canonical_name": "Sauvage", "canonical_brand": "Dior",
                "product_identity": "legacy-product-a", "variant_id": "variant-a",
                "size_ml": 100, "concentration": "Eau de Parfum",
            },
            {
                "canonical_name": "Sauvage", "canonical_brand": "Dior",
                "product_identity": "legacy-product-b", "variant_id": "variant-b",
                "size_ml": 100, "concentration": "Eau de Parfum",
            },
        ]
        adapted = adapt_legacy_matcher_results(rows, matches)
        self.assertEqual(adapted["results"], [])
        self.assertEqual(
            adapted["uncomparable"][0]["reason"],
            "multiple_legacy_product_identities_for_comparison_identity",
        )

    def test_legacy_adapter_aggregates_distinct_variant_ids_for_same_size_format(self):
        base_row = {
            "store": "Deloox BE",
            "name": "Sauvage",
            "brand": "Dior",
            "concentration": "Eau de Parfum",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "shipping_cost": "4.95",
        }
        rows = [
            {**base_row, "url": "https://www.deloox.be/p/sauvage-a", "sku": "sku-a"},
            {**base_row, "url": "https://www.deloox.be/p/sauvage-b", "sku": "sku-b"},
        ]
        matches = [
            {
                "canonical_name": "Sauvage",
                "canonical_brand": "Dior",
                "product_identity": "sauvage-id",
                "variant_id": "legacy-variant-a",
                "size_ml": 100,
                "concentration": "Eau de Parfum",
            },
            {
                "canonical_name": "Sauvage",
                "canonical_brand": "Dior",
                "product_identity": "sauvage-id",
                "variant_id": "legacy-variant-b",
                "size_ml": 100,
                "concentration": "Eau de Parfum",
            },
        ]
        adapted = adapt_legacy_matcher_results(rows, matches)
        self.assertEqual(len(adapted["results"]), 1)
        self.assertEqual(len(adapted["results"][0]["offers"]), 2)
        self.assertEqual(len(adapted["uncomparable"]), 0)
        comparison = compare_captured_search_outputs(adapted, adapted)
        self.assertTrue(comparison["comparison"]["exact_parity"])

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

    def test_actual_product_matcher_output_adapts_to_legacy_shadow_contract(self):
        matcher = ProductMatcher(catalog=[{
            "product_id": "legacy-product-1",
            "brand": "Dior",
            "canonical_name": "Sauvage",
            "formats_ml": [100],
        }])
        row = {
            "store": "Deloox BE",
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage",
            "shipping_cost": "4.95",
            "sku": "deloox-sauvage-100",
        }
        matched = matcher.match(row, "Dior Sauvage")
        self.assertIsInstance(matched, dict)
        self.assertEqual(matched["canonical_name"], "Sauvage")
        self.assertEqual(matched["canonical_brand"], "Dior")
        self.assertEqual(matched["variant_id"], "legacy-product-1:100")

        from product_matcher import normalize_concentration
        matched["concentration"] = normalize_concentration(row["name"])
        adapted = adapt_legacy_matcher_results([row], [matched])
        self.assertEqual(len(adapted["results"]), 1)
        product = adapted["results"][0]
        self.assertEqual(product["concentration"], "edp")
        self.assertEqual(product["size_ml"], 100)
        self.assertEqual(product["offers"][0]["external_product_id"], "deloox-sauvage-100")

    def test_live_capture_calls_only_injected_persisted_search_functions(self):
        calls = []
        legacy_rows = [{
            "store": "Deloox BE",
            "name": "Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "size_ml": 100,
            "price": "79.95",
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.deloox.be/p/sauvage?legacy=1",
            "shipping_cost": "4.95",
        }]

        def legacy_search(query, limit):
            calls.append(("legacy_search", query, limit))
            return legacy_rows

        def legacy_match(row, query):
            calls.append(("legacy_match", query))
            return {
                "canonical_name": "Sauvage",
                "canonical_brand": "Dior",
                "catalog_id": "legacy-product-1",
                "variant_id": "legacy-variant-100",
                "size_ml": 100,
            }

        def postgres_search(query):
            calls.append(("postgres_search", query))
            return catalog_payload()

        result = capture_search_comparison(
            "Dior Sauvage",
            legacy_search=legacy_search,
            legacy_match=legacy_match,
            catalog_search=postgres_search,
            limit=12,
        )
        self.assertEqual(calls, [
            ("legacy_search", "Dior Sauvage", 12),
            ("legacy_match", "Dior Sauvage"),
            ("postgres_search", "Dior Sauvage"),
        ])
        self.assertEqual(result["mode"], "read-only-live-shadow-capture")
        self.assertFalse(result["side_effects"])
        self.assertFalse(result["snapshot_persisted"])
        self.assertEqual(result["retailer_requests"], 0)
        self.assertTrue(result["comparable"])
        self.assertTrue(result["comparison"]["exact_parity"])

    def test_capture_rejects_invalid_query_before_calling_engines(self):
        calls = []
        with self.assertRaisesRegex(ValueError, "query"):
            capture_search_comparison(
                "",
                legacy_search=lambda query, limit: calls.append("legacy") or [],
                legacy_match=lambda row, query: None,
                catalog_search=lambda query: calls.append("catalog") or {},
            )
        self.assertEqual(calls, [])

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

    def test_comparator_wrapper_never_reports_exact_parity_with_uncomparable_rows(self):
        snapshot = {
            "results": [],
            "uncomparable": [{"index": 0, "reason": "missing_variant_id"}],
        }
        result = compare_captured_search_outputs(snapshot, {"results": []})
        self.assertFalse(result["comparable"])
        self.assertFalse(result["comparison_complete"])
        self.assertIsNone(result["comparison"]["exact_parity"])


if __name__ == "__main__":
    unittest.main()
