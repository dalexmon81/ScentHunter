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
                "query_aliases": ["L'Homme"],
                "variants": [
                    {"canonical_name": "L'Homme"},
                    {"canonical_name": "L Homme"},
                ],
            }],
        )
        family = matcher._family_for_query("L'Homme")
        result = matcher._family_variant_for_offer(
            {
                "brand": "Maison Test",
                "name": "L'Homme",
                "url": "https://shop.example/maison-test-product",
            },
            family,
        )
        self.assertIsNone(result)

if __name__ == "__main__":
    unittest.main()
