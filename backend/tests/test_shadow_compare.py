import unittest

from app.monitoring.shadow_compare import compare_search_snapshots


def snapshot(*, price="49.90", url="https://shop.example/p/item?utm_source=old#offer",
             availability="in_stock", shipping_cost="4.90"):
    return {
        "results": [{
            "brand": "Dior",
            "name": "Sauvage",
            "concentration": "EDP",
            "size_ml": "100",
            "format": "standard",
            "offers": [{
                "store": "deloox-be",
                "url": url,
                "price": price,
                "currency": "EUR",
                "availability": availability,
                "shipping_cost": shipping_cost,
                "captured_at": "2026-11-30T03:00:00Z",
            }],
        }],
    }


class ShadowSnapshotComparisonTests(unittest.TestCase):
    def test_exact_parity_ignores_url_tracking_and_capture_time(self):
        old = snapshot()
        new = snapshot(url="https://SHOP.example/p/item?campaign=new")
        new["results"][0]["offers"][0]["captured_at"] = "2026-11-30T03:10:00Z"
        result = compare_search_snapshots(old, new)
        self.assertTrue(result["exact_parity"])
        self.assertEqual(result["mismatch_rate"], 0.0)
        self.assertEqual(result["compared_entities"], 2)

    def test_curated_seed_brand_aliases_match_without_fuzzy_brand_matching(self):
        cases = (
            ("Dior", "Christian Dior"),
            ("Nishane", "Nishane Istanbul"),
        )
        for legacy_brand, catalog_brand in cases:
            with self.subTest(legacy=legacy_brand, catalog=catalog_brand):
                old = snapshot()
                new = snapshot()
                old["results"][0]["brand"] = legacy_brand
                new["results"][0]["brand"] = catalog_brand
                self.assertTrue(compare_search_snapshots(old, new)["exact_parity"])

    def test_brand_matching_does_not_use_substrings_or_fuzzy_tokens(self):
        old = snapshot()
        new = snapshot()
        old["results"][0]["brand"] = "Dior"
        new["results"][0]["brand"] = "Dior Homme"
        result = compare_search_snapshots(old, new)
        self.assertFalse(result["exact_parity"])
        self.assertEqual(result["missing_products_in_catalog"], 1)
        self.assertEqual(result["extra_products_in_catalog"], 1)

    def test_curated_acqua_di_gio_name_spellings_match(self):
        cases = (
            ("Acqua di Gio", "Acqua di Giò"),
            ("Acqua di Gio Profondo", "Acqua di Giò Profondo"),
        )
        for legacy_name, catalog_name in cases:
            with self.subTest(legacy=legacy_name, catalog=catalog_name):
                old = snapshot()
                new = snapshot()
                old["results"][0]["name"] = legacy_name
                new["results"][0]["name"] = catalog_name
                self.assertTrue(compare_search_snapshots(old, new)["exact_parity"])

    def test_generic_accent_difference_does_not_create_name_alias(self):
        old = snapshot()
        new = snapshot()
        old["results"][0]["name"] = "Cafe"
        new["results"][0]["name"] = "Café"
        result = compare_search_snapshots(old, new)
        self.assertFalse(result["exact_parity"])
        self.assertEqual(result["missing_products_in_catalog"], 1)
        self.assertEqual(result["extra_products_in_catalog"], 1)

    def test_name_punctuation_is_not_removed_to_create_identity(self):
        old = snapshot()
        new = snapshot()
        old["results"][0]["name"] = "L'Homme"
        new["results"][0]["name"] = "L Homme"
        result = compare_search_snapshots(old, new)
        self.assertFalse(result["exact_parity"])
        self.assertEqual(result["missing_products_in_catalog"], 1)
        self.assertEqual(result["extra_products_in_catalog"], 1)

    def test_intense_concentration_aliases_match_legacy_tokens(self):
        cases = (
            ("edp_intense", "eau de parfum intense"),
            ("edp_intense", "intense eau de parfum"),
            ("edp_intense", "EDP intense"),
            ("edt_intense", "eau de toilette intense"),
            ("edt_intense", "intense eau de toilette"),
            ("edt_intense", "EDT intense"),
            ("parfum_intense", "parfum intense"),
        )
        for legacy_value, catalog_value in cases:
            with self.subTest(legacy=legacy_value, catalog=catalog_value):
                old = snapshot()
                new = snapshot()
                old["results"][0]["concentration"] = legacy_value
                new["results"][0]["concentration"] = catalog_value
                self.assertTrue(compare_search_snapshots(old, new)["exact_parity"])

    def test_product_matcher_concentration_tokens_match_catalog_labels(self):
        cases = (
            ("edp", "eau de parfum"),
            ("edt", "eau de toilette"),
            ("edc", "eau de cologne"),
            ("edp_intense", "intense edp"),
            ("edt_intense", "intense edt"),
        )
        for legacy_value, catalog_value in cases:
            with self.subTest(legacy=legacy_value, catalog=catalog_value):
                old = snapshot()
                new = snapshot()
                old["results"][0]["concentration"] = legacy_value
                new["results"][0]["concentration"] = catalog_value
                self.assertTrue(compare_search_snapshots(old, new)["exact_parity"])

    def test_price_availability_and_shipping_differences_are_reported(self):
        result = compare_search_snapshots(
            snapshot(),
            snapshot(price="50.00", availability="out_of_stock", shipping_cost=None),
        )
        self.assertFalse(result["exact_parity"])
        self.assertEqual(result["offer_field_mismatch_count"], 1)
        self.assertEqual(
            result["offer_field_mismatch_details"][0]["fields"],
            ["price", "availability", "shipping_cost"],
        )

    def test_missing_and_extra_products_and_offers_are_counted(self):
        old = snapshot()
        new = {"results": []}
        result = compare_search_snapshots(old, new)
        self.assertEqual(result["missing_products_in_catalog"], 1)
        self.assertEqual(result["missing_offers_in_catalog"], 1)
        self.assertEqual(result["extra_products_in_catalog"], 0)
        self.assertEqual(result["mismatch_rate"], 1.0)

    def test_invalid_url_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "HTTP"):
            compare_search_snapshots(snapshot(), snapshot(url="javascript:alert(1)"))

    def test_missing_offer_url_requires_external_identity(self):
        payload = snapshot(url=None)
        with self.assertRaisesRegex(ValueError, "url or external_product_id"):
            compare_search_snapshots(payload, payload)

    def test_external_product_id_can_identify_offer_without_url(self):
        payload = snapshot(url=None)
        offer = payload["results"][0]["offers"][0]
        offer["external_product_id"] = "retailer-123"
        result = compare_search_snapshots(payload, payload)
        self.assertTrue(result["exact_parity"])

    def test_duplicate_product_identity_is_rejected(self):
        payload = snapshot()
        payload["results"].append(dict(payload["results"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate product"):
            compare_search_snapshots(payload, payload)

    def test_invalid_price_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "offer.price"):
            compare_search_snapshots(snapshot(price="NaN"), snapshot(price="NaN"))

    def test_unknown_shipping_is_not_treated_as_zero(self):
        result = compare_search_snapshots(
            snapshot(shipping_cost=None),
            snapshot(shipping_cost="0"),
        )
        self.assertEqual(
            result["offer_field_mismatch_details"][0]["fields"],
            ["shipping_cost"],
        )


if __name__ == "__main__":
    unittest.main()
