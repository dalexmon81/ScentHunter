"""Passo 3 Sabina regression tests (2026-12-11).

Azzaro The Most Wanted family on Sabina:
- EDP Intense page title is "The Most Wanted Intense",
  explicit field "Concentracion: Eau de Parfum".
- EDT Intense page title is the bare "The Most Wanted",
  explicit field "Concentracion: Eau de toilette".
- Parfum page title is the same bare "The Most Wanted",
  explicit field "Concentracion: Parfum".

The seed stores the Parfum product with concentration "Parfum Intense",
which normalization must recognize, and the legacy matcher must honour
the explicit retailer concentration instead of matching on title alone
(both bare-title products used to land on the Parfum variant, and the
EDP Intense title matched the EDT product's "The Most Wanted Intense"
alias).
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.catalog.normalization import (
    extract_concentration,
    normalize_fragrance_name,
)
from backend.scenthunter_next_engine.catalog_repository import CatalogRepository
from backend.scenthunter_next_engine.canonical_matcher import CanonicalMatcher
from backend.scenthunter_next_engine.models import MatchStatus, RetailerOffer


class ParfumIntenseNormalizationTests(unittest.TestCase):
    def test_parfum_intense_is_parfum_concentration(self) -> None:
        self.assertEqual(extract_concentration("Parfum Intense"), "parfum")
        self.assertEqual(
            extract_concentration("The Most Wanted Parfum Intense 50 ml"),
            "parfum",
        )

    def test_parfum_intense_name_collapses_to_parfum_product(self) -> None:
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum Intense"),
            "the most wanted",
        )
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum"),
            "the most wanted",
        )

    def test_edp_and_edt_intense_stay_distinct(self) -> None:
        self.assertEqual(
            extract_concentration("Eau de Parfum Intense"), "edp"
        )
        self.assertEqual(
            extract_concentration("Eau de Toilette Intense"), "edt"
        )
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Eau de Parfum Intense"),
            "the most wanted intense",
        )
        self.assertEqual(
            normalize_fragrance_name(
                "The Most Wanted Eau de Toilette Intense"
            ),
            "the most wanted intense",
        )

    def test_extrait_still_wins_over_parfum_intense(self) -> None:
        self.assertEqual(
            extract_concentration("Extrait de Parfum Intense"), "extrait"
        )


class SabinaMostWantedLegacyMatcherTests(unittest.TestCase):
    """Mini catalog mirroring the three seed products (50 ml variants)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        catalog_path = Path(self.temp_dir.name) / "product_catalog.json"
        catalog_path.write_text(
            json.dumps({
                "products": [
                    {
                        "product_id": "SH-AUTO-0002",
                        "brand_name": "Azzaro",
                        "canonical_name": "The Most Wanted Eau de Parfum Intense",
                        "aliases": [
                            "Azzaro - The Most Wanted Eau de Parfum Intense",
                            "The Most Wanted Eau de Parfum Intense",
                        ],
                        "concentration": "Eau de Parfum",
                    },
                    {
                        "product_id": "SH-AUTO-0012",
                        "brand_name": "Azzaro",
                        "canonical_name": "The Most Wanted Eau de Toilette Intense",
                        "aliases": [
                            "Azzaro - The Most Wanted Eau de Toilette Intense",
                            "The Most Wanted Intense",
                            "The Most Wanted Eau de Toilette Intense",
                        ],
                        "concentration": "Eau de Toilette Intense",
                    },
                    {
                        "product_id": "SH-0012",
                        "brand_name": "Azzaro",
                        "canonical_name": "The Most Wanted Parfum",
                        "aliases": [
                            "Azzaro The Most Wanted Parfum",
                            "Azzaro The Most Wanted Parfum Intense",
                            "The Most Wanted Parfum Intense",
                        ],
                        "concentration": "Parfum Intense",
                    },
                ],
                "variants": [
                    {
                        "product_id": "SH-AUTO-0002",
                        "variant_id": "VAR-edp-50",
                        "size_ml": 50,
                        "aliases": ["Azzaro The Most Wanted"],
                    },
                    {
                        "product_id": "SH-AUTO-0012",
                        "variant_id": "VAR-edt-50",
                        "size_ml": 50,
                        "aliases": ["The Most Wanted Intense"],
                    },
                    {
                        "product_id": "SH-0012",
                        "variant_id": "VAR-parfum-50",
                        "size_ml": 50,
                        "aliases": ["Azzaro The Most Wanted Parfum"],
                    },
                ],
            }),
            encoding="utf-8",
        )
        self.matcher = CanonicalMatcher(
            CatalogRepository.from_file(catalog_path)
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _sabina_offer(self, title: str, concentration: str) -> RetailerOffer:
        return RetailerOffer(
            retailer="sabina",
            raw_name=title,
            brand_raw="Azzaro",
            size_ml=50,
            concentration=concentration,
        )

    def test_bare_title_edt_does_not_match_parfum_variant(self) -> None:
        result = self.matcher.match(
            self._sabina_offer("The Most Wanted", "Eau de toilette")
        )
        self.assertIs(result.status, MatchStatus.UNRESOLVED)
        self.assertEqual(result.reason, "canonical_concentration_conflict")

    def test_bare_title_parfum_matches_parfum_variant(self) -> None:
        result = self.matcher.match(
            self._sabina_offer("The Most Wanted", "Parfum")
        )
        self.assertIs(result.status, MatchStatus.MATCHED)
        self.assertEqual(result.canonical_product_id, "SH-0012")
        self.assertEqual(result.canonical_variant_id, "VAR-parfum-50")

    def test_intense_title_edp_does_not_match_edt_alias(self) -> None:
        result = self.matcher.match(
            self._sabina_offer("The Most Wanted Intense", "Eau de Parfum")
        )
        self.assertIs(result.status, MatchStatus.UNRESOLVED)
        self.assertEqual(result.reason, "canonical_concentration_conflict")

    def test_intense_title_edt_matches_edt_variant(self) -> None:
        result = self.matcher.match(
            self._sabina_offer(
                "The Most Wanted Intense", "Eau de toilette"
            )
        )
        self.assertIs(result.status, MatchStatus.MATCHED)
        self.assertEqual(result.canonical_product_id, "SH-AUTO-0012")
        self.assertEqual(result.canonical_variant_id, "VAR-edt-50")


if __name__ == "__main__":
    unittest.main()
