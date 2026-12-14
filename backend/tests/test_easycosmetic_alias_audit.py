from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from scenthunter_next_engine.catalog_repository import CatalogRepository
from scenthunter_next_engine.models import MatchStatus, OfferMatch, RetailerOffer
from scripts.easycosmetic_alias_audit import audit, reviewed_alias_target


class EasycosmeticAliasAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = CatalogRepository.from_file(
            Path(__file__).resolve().parents[1] / "product_catalog.json"
        )
        cls.offer = RetailerOffer(
            retailer="easycosmetic",
            raw_name="French Avenue Liquid Brun Eau de Parfum Spray (100 ml)",
            brand_raw="French Avenue",
            size_ml=100,
            concentration="EDP",
        )

    def test_evidenced_alias_is_already_an_exact_match(self):
        alias = reviewed_alias_target(self.offer, self.catalog)
        self.assertIsNotNone(alias)
        self.assertEqual((alias.product_id, alias.variant_id),
                         ("SH-0030", "VAR-f87146c82d167f4c"))
        result = audit([self.offer], self.catalog)
        self.assertEqual(result["categories"], {"already_exact": 1})
        self.assertEqual(result["rows"][0]["baseline_status"], "matched")

    def test_alias_does_not_accept_other_identities_or_unexamined_evidence(self):
        for offer in (
            replace(self.offer, raw_name=self.offer.raw_name.replace("Liquid Brun", "Liquid Brun Limited Edition")),
            replace(self.offer, raw_name=self.offer.raw_name.replace("Parfum", "Toilette")),
            replace(self.offer, raw_name=self.offer.raw_name.replace("100 ml", "150 ml")),
            replace(self.offer, raw_name=self.offer.raw_name.replace("Liquid Brun", "Liquid Bronze")),
            replace(self.offer, raw_name=self.offer.raw_name + " (man)"),
            replace(self.offer, brand_raw="French Avenue Paris"),
            replace(self.offer, concentration="EDT"),
            replace(self.offer, size_ml=150),
            replace(self.offer, size_ml=100.0),
            replace(self.offer, retailer="another-retailer"),
            replace(self.offer, raw_payload={"is_refill": True}),
        ):
            with self.subTest(offer=offer):
                self.assertIsNone(reviewed_alias_target(offer, self.catalog))

    def test_duplicate_identity_is_not_a_review_candidate(self):
        product = self.catalog.get("SH-0030")
        duplicate = replace(
            product, product_id="duplicate",
            variants=(replace(product.variants[0], variant_id="duplicate-variant"),),
        )
        catalog = CatalogRepository(
            (*self.catalog.all_products(), duplicate), self.catalog.source
        )
        self.assertIsNone(reviewed_alias_target(self.offer, catalog))

    def test_no_exact_is_reported_as_reviewable_only_for_allowlisted_identity(self):
        others = [
            replace(self.offer, raw_name=self.offer.raw_name.replace("Brun", "Bronze")),
            replace(self.offer, raw_name=self.offer.raw_name.replace("Brun", "Brun Limited Edition")),
            replace(self.offer, concentration="EDT"),
            replace(self.offer, size_ml=150),
            replace(self.offer, brand_raw="French Avenue Paris"),
        ]

        def unresolved(offer):
            return OfferMatch(
                offer=offer, status=MatchStatus.UNRESOLVED,
                reason="no_exact_canonical_name_and_brand_match",
            )

        with patch("scripts.easycosmetic_alias_audit.CanonicalMatcher") as matcher:
            matcher.return_value.match.side_effect = unresolved
            result = audit([self.offer, *others], self.catalog)
        self.assertEqual(result["categories"], {
            "recoverable_by_alias_review": 1, "leave_no_exact": 5,
        })
        self.assertEqual(result["baseline_no_exact"], 6)
        self.assertEqual(result["reviewable_by_alias"], 1)
        self.assertEqual(result["projected_no_exact_if_all_reviewed"], 5)
        self.assertEqual(result["mode"], "offline_review_only_no_promotion")


if __name__ == "__main__":
    unittest.main()
