"""Regression tests for cached sibling-family candidate selection."""
import unittest

from product_matcher import ProductMatcher


class ProductMatcherSiblingFamilyCacheTests(unittest.TestCase):
    def test_reuses_sibling_family_candidates_for_broad_query(self):
        matcher = ProductMatcher(
            catalog=[],
            family_registry=[
                {
                    "family_id": "liquid-brun",
                    "brand": "French Avenue",
                    "query_aliases": ["Liquid Brun"],
                    "variants": [{"canonical_name": "Liquid Brun"}],
                },
                {
                    "family_id": "liquid-brun-limited",
                    "brand": "French Avenue",
                    "query_aliases": ["Liquid Brun Limited Edition"],
                    "variants": [{"canonical_name": "Liquid Brun Limited Edition"}],
                },
            ],
        )
        family = matcher._family_for_query("Liquid Brun")
        first = matcher._sibling_family_candidates(family, "Liquid Brun")
        second = matcher._sibling_family_candidates(family, " Liquid Brun ")

        self.assertEqual([item["family_id"] for item in first], ["liquid-brun-limited"])
        self.assertIs(first, second)
        self.assertEqual(len(matcher._family_sibling_cache), 1)


class ProductMatcherIdentityCollisionTests(unittest.TestCase):
    def _assert_lossy_name_collision_stays_unresolved(self, first_name, second_name, offer_name):
        matcher = ProductMatcher(
            catalog=[
                {
                    "product_id": "canonical-1",
                    "brand_name": "Maison Test",
                    "canonical_name": first_name,
                },
                {
                    "product_id": "canonical-2",
                    "brand_name": "Maison Test",
                    "canonical_name": second_name,
                },
            ]
        )
        product, method, _score = matcher._best_match(
            {
                "brand": "Maison Test",
                "name": offer_name,
                "url": "https://shop.example/maison-test-product-100ml",
            }
        )
        self.assertIsNone(product)
        self.assertEqual(method, "ambiguous_identity")

    def test_apostrophe_collision_does_not_choose_first_catalog_row(self):
        self._assert_lossy_name_collision_stays_unresolved(
            "L'Homme", "L Homme", "L'Homme"
        )

    def test_accent_collision_does_not_choose_first_catalog_row(self):
        self._assert_lossy_name_collision_stays_unresolved(
            "Cafe", "Café", "Cafe"
        )

    def test_family_registry_collision_does_not_choose_first_variant(self):
        matcher = ProductMatcher(
            catalog=[],
            family_registry=[{
                "family_id": "test-family",
                "brand": "Maison Test",
                "query_aliases": ["Cafe"],
                "variants": [
                    {"canonical_name": "Cafe"},
                    {"canonical_name": "Café"},
                ],
            }],
        )
        family = matcher._family_for_query("Cafe")
        result = matcher._family_variant_for_offer(
            {
                "brand": "Maison Test",
                "name": "Cafe",
                "url": "https://shop.example/maison-test-product",
            },
            family,
        )
        self.assertIsNone(result)

    def test_tester_offer_does_not_match_regular_catalog_product(self):
        matcher = ProductMatcher(catalog=[{
            "product_id": "sauvage-edp-regular",
            "brand_name": "Dior",
            "canonical_name": "Sauvage",
            "concentration": "Eau de Parfum",
            "formats_ml": [100],
        }])
        product, method, _score = matcher._best_match({
            "brand": "Dior",
            "name": "Sauvage Eau de Parfum Tester 100 ml",
        })
        self.assertIsNone(product)
        self.assertEqual(method, "identity_conflict")

    def test_edt_offer_does_not_match_edp_catalog_product_without_url(self):
        matcher = ProductMatcher(catalog=[{
            "product_id": "sauvage-edp",
            "brand_name": "Dior",
            "canonical_name": "Sauvage",
            "concentration": "Eau de Parfum",
            "formats_ml": [100],
        }])
        product, method, _score = matcher._best_match({
            "brand": "Dior",
            "name": "Sauvage Eau de Toilette 100 ml",
        })
        self.assertIsNone(product)
        self.assertEqual(method, "identity_conflict")

    def test_multipack_offer_does_not_match_single_bottle_catalog_product(self):
        matcher = ProductMatcher(catalog=[{
            "product_id": "sauvage-edp-50",
            "brand_name": "Dior",
            "canonical_name": "Sauvage",
            "concentration": "Eau de Parfum",
            "formats_ml": [50],
        }])
        product, method, _score = matcher._best_match({
            "brand": "Dior",
            "name": "Sauvage Eau de Parfum 2 x 50 ml",
        })
        self.assertIsNone(product)
        self.assertEqual(method, "identity_conflict")

    def test_family_variant_rejects_explicit_concentration_conflict(self):
        matcher = ProductMatcher(
            catalog=[],
            family_registry=[{
                "family_id": "sauvage-family",
                "brand": "Dior",
                "query_aliases": ["Sauvage"],
                "variants": [{
                    "canonical_name": "Sauvage",
                    "concentration": "Eau de Parfum",
                    "formats_ml": [100],
                }],
            }],
        )
        family = matcher._family_for_query("Sauvage")
        result = matcher._family_variant_for_offer(
            {
                "brand": "Dior",
                "name": "Sauvage Eau de Toilette 100 ml",
            },
            family,
        )
        self.assertIsNone(result)

    def test_family_variant_rejects_tester_when_registry_is_regular(self):
        matcher = ProductMatcher(
            catalog=[],
            family_registry=[{
                "family_id": "sauvage-family",
                "brand": "Dior",
                "query_aliases": ["Sauvage"],
                "variants": [{"canonical_name": "Sauvage"}],
            }],
        )
        family = matcher._family_for_query("Sauvage")
        result = matcher._family_variant_for_offer(
            {
                "brand": "Dior",
                "name": "Sauvage Eau de Parfum Tester 100 ml",
            },
            family,
        )
        self.assertIsNone(result)

    def test_shared_brand_only_alias_is_not_a_product_identity(self):
        matcher = ProductMatcher(
            catalog=[
                {
                    "product_id": "acqua-di-gio",
                    "brand_name": "Armani",
                    "canonical_name": "Acqua di Gio",
                    "aliases": ["Giorgio Armani"],
                },
                {
                    "product_id": "armani-code",
                    "brand_name": "Armani",
                    "canonical_name": "Armani Code",
                    "aliases": ["Giorgio Armani"],
                },
            ]
        )
        product, method, _score = matcher._best_match(
            {"brand": "Armani", "name": "Giorgio Armani"}
        )
        self.assertIsNone(product)
        self.assertEqual(method, "ambiguous_identity")

    def test_distinct_url_concentration_can_resolve_exact_name_collision(self):
        matcher = ProductMatcher(
            catalog=[
                {
                    "product_id": "sauvage-edt",
                    "brand_name": "Dior",
                    "canonical_name": "Sauvage",
                    "concentration": "Eau de Toilette",
                },
                {
                    "product_id": "sauvage-edp",
                    "brand_name": "Dior",
                    "canonical_name": "Sauvage Eau de Parfum",
                    "concentration": "Eau de Parfum",
                },
            ]
        )
        product, method, score = matcher._best_match(
            {
                "brand": "Dior",
                "name": "Sauvage",
                "url": "https://shop.example/dior-sauvage-eau-de-parfum-100ml",
            }
        )
        self.assertIsNotNone(product)
        self.assertEqual(product.catalog_id, "sauvage-edp")
        self.assertEqual(method, "url_identity")
        self.assertGreaterEqual(score, 0.72)

if __name__ == "__main__":
    unittest.main()
