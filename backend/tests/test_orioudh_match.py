import os
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

from backend.app.catalog.orioudh_match import (  # noqa: E402
    catalog_candidates, classify_unmatched, extract_fragrance_name,
    gs1_valid, normalize_concentration, perfumemarket_assessment,
    reason_counts)


def prop(vendor, title, conc="EDP", size=100.0):
    return SimpleNamespace(vendor=vendor, title=title, concentration=conc,
                           size_ml=size)


INDEX = {
    "__brands__": {"french avenue", "armaf", "rayhaan"},
    ("french avenue", "liquid brun"): [
        {"concentration": "Eau de Parfum", "size_ml": 100}],
    ("french avenue", "spirito mystic"): [
        {"concentration": "Eau de Parfum", "size_ml": 100}],
    ("rayhaan", "azul"): [],
}


class TestExtract(unittest.TestCase):
    def test_by_brand_format(self):
        self.assertEqual(extract_fragrance_name(
            "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml",
            "French Avenue"), "Liquid Brun")

    def test_concentration_before_by_brand(self):
        self.assertEqual(extract_fragrance_name(
            "Elaf Fleur Eau de Parfum 100ml by Arabiyat Prestige - "
            "Women Perfume - EDP - 100ml", "Arabiyat Prestige"),
            "Elaf Fleur")

    def test_brand_prefix_perfumemarket(self):
        self.assertEqual(extract_fragrance_name(
            "French Avenue Liquid Brun 100ml EDP - Men",
            "French Avenue"), "Liquid Brun")

    def test_no_space_suffix(self):
        self.assertEqual(extract_fragrance_name(
            "Odyssey Mandarin Sky by Armaf - Men Perfume - EDP- 100 ml",
            "Armaf"), "Odyssey Mandarin Sky")


class TestConcentration(unittest.TestCase):
    def test_retailer_typos_extrait(self):
        self.assertEqual(normalize_concentration(
            "Extract de parfum"), "Extrait")
        self.assertEqual(normalize_concentration(
            "Extrait de Perfume"), "Extrait")

    def test_specific_wins_generic(self):
        self.assertEqual(normalize_concentration(
            "Men Perfume - EDP"), "EDP")

    def test_ambiguous_none(self):
        self.assertIsNone(normalize_concentration("EDP EDT"))


class TestClassify(unittest.TestCase):
    def test_brand_not_in_catalog(self):
        self.assertEqual(classify_unmatched(prop(
            "Fragrance World",
            "X by Fragrance World - Men Perfume - EDP - 100 ml"), INDEX),
            "brand_not_in_catalog")

    def test_fragrance_not_in_catalog(self):
        self.assertEqual(classify_unmatched(prop(
            "Armaf", "Nuovo by Armaf - Men Perfume - EDP - 100 ml"),
            INDEX), "fragrance_not_in_catalog")

    def test_no_variant(self):
        self.assertEqual(classify_unmatched(prop(
            "Rayhaan", "Azul by Rayhaan - Men Perfume - EDP - 100 ml"),
            INDEX), "catalog_product_no_variant")

    def test_concentration_mismatch_extract(self):
        # Spirito Mystic catalogo EDP, Orioudh dichiara Extract:
        # mismatch vero, mai promuovere come EDP.
        self.assertEqual(classify_unmatched(prop(
            "French Avenue",
            "Spirito Mystic by French Avenue - Unisex Perfume - "
            "Extract de parfum - 100 ml", conc="Parfum"), INDEX),
            "variant_concentration_mismatch")

    def test_matchable_liquid_brun(self):
        self.assertEqual(classify_unmatched(prop(
            "French Avenue",
            "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml"),
            INDEX), "matchable")

    def test_reason_counts_and_candidates(self):
        props = [
            prop("Fragrance World",
                 "Alpha by Fragrance World - Men Perfume - EDP - 100 ml"),
            prop("Fragrance World",
                 "Alpha by Fragrance World - Men Perfume - EDP - 100 ml"),
            prop("French Avenue",
                 "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml"),
        ]
        counts = reason_counts(props, INDEX)
        self.assertEqual(counts["brand_not_in_catalog"], 2)
        self.assertEqual(counts["matchable"], 1)
        cands = catalog_candidates(props, INDEX)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["count"], 2)
        self.assertEqual(cands[0]["fragrance"], "Alpha")


class TestPerfumemarket(unittest.TestCase):
    def test_gs1(self):
        self.assertTrue(gs1_valid("6290360375694"))   # Liquid Brun UPC
        self.assertFalse(gs1_valid("6290360375695"))
        self.assertFalse(gs1_valid("311938"))          # SKU Orioudh

    def test_assessment(self):
        products = [
            {"title": "French Avenue Liquid Brun 100ml EDP - Men",
             "product_type": "Perfume",
             "variants": [{"sku": "6290360375694"}]},
            {"title": "La Roche-Posay Effaclar 40ml",
             "product_type": "Skincare",
             "variants": [{"sku": "3337875549493"}]},
        ]
        out = perfumemarket_assessment(products)
        self.assertEqual(out["perfume_type"], 1)
        self.assertTrue(out["liquid_brun"])
        self.assertEqual(out["verdict"],
                         "gtin_first_filtered_perfume_only")


class TestPromoteRecord(unittest.TestCase):
    def test_record_has_clean_fragrance_and_concentration(self):
        from backend.app.workers.shopify_promote import proposal_record
        p = SimpleNamespace(
            retailer="orioudh", vendor="French Avenue",
            title="Spirito Mystic by French Avenue - Unisex Perfume - "
                  "Extract de parfum - 100 ml",
            concentration="Parfum", size_ml=100.0,
            price_eur=Decimal("39.90"), available=True,
            url="https://orioudh.com/products/x?variant=1",
            variant_id=1, sku="123",
            captured_at=datetime.now(timezone.utc))
        rec = proposal_record(p)
        self.assertEqual(rec["fragrance"], "Spirito Mystic")
        self.assertEqual(rec["concentration"], "Extrait")


if __name__ == "__main__":
    unittest.main()
