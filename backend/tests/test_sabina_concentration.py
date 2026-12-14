from __future__ import annotations

import unittest

from scrapers.sabina.scraper import extract_concentration


class SabinaConcentrationTests(unittest.TestCase):
    def test_labeled_concentration_wins_over_page_wide_extrait_bleed(self):
        # Replica of the live Liquid Brun page (2026-12-11): the product
        # declares "Concentration: Eau de Parfum", while unrelated
        # page-wide text mentions extrait. The old rule order labelled
        # the product "Extrait de Parfum" and the re-fetch conflicted
        # with the canonical Eau de Parfum variant.
        page_text = (
            "Liquid Brun Concentration : Eau de Parfum Presentation : "
            "Vaporizer Customers who buy this item also bought: "
            "Some Extrait de Parfum 100 ml"
        )
        concentration, _source = extract_concentration("Liquid Brun", page_text)
        self.assertEqual(concentration, "Eau de Parfum")

    def test_spanish_labeled_concentration(self):
        concentration, _source = extract_concentration(
            "Liquid Brun",
            "Concentración: Eau de Parfum Extrait de Parfum recomendado",
        )
        self.assertEqual(concentration, "Eau de Parfum")

    def test_title_concentration_wins_over_page_bleed(self):
        concentration, _source = extract_concentration(
            "Liquid Brun Eau de Parfum",
            "Extrait de Parfum Eau de Toilette",
        )
        self.assertEqual(concentration, "Eau de Parfum")

    def test_ambiguous_page_wide_evidence_stays_unknown(self):
        concentration, source = extract_concentration(
            "Liquid Brun",
            "Eau de Parfum Extrait de Parfum",
        )
        self.assertIsNone(concentration)
        self.assertIsNone(source)

    def test_single_page_wide_concentration_still_extracted(self):
        concentration, _source = extract_concentration(
            "Liquid Brun",
            "This Eau de Parfum was created for the contemporary man",
        )
        self.assertEqual(concentration, "Eau de Parfum")

    def test_genuine_extrait_product_keeps_extrait(self):
        concentration, _source = extract_concentration(
            "Liquid Brun Limited Edition",
            "Concentration : Extrait de Parfum Eau de Parfum",
        )
        self.assertEqual(concentration, "Extrait de Parfum")


if __name__ == "__main__":
    unittest.main()
