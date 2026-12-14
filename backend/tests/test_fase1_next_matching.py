import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.catalog.fase1_next_matching import (
    coverage_math, extract_concentration, extract_size_ml,
    pending_key, propose_match, triage_pending)

AZZARO = [
    {"id": "edp50", "brand": "Azzaro", "name": "The Most Wanted Eau de Parfum Intense",
     "aliases": ["The Most Wanted Intense"], "concentration": "edp", "size_ml": 50},
    {"id": "edt50", "brand": "Azzaro", "name": "The Most Wanted Eau de Toilette Intense",
     "aliases": ["The Most Wanted Intense"], "concentration": "edt", "size_ml": 50},
    {"id": "parfum50", "brand": "Azzaro", "name": "The Most Wanted Parfum Intense",
     "concentration": "parfum", "size_ml": 50},
]


class ExtractTests(unittest.TestCase):
    def test_edp_intense_is_not_parfum(self):
        self.assertEqual(extract_concentration("The Most Wanted Eau de Parfum Intense"), "edp")
        self.assertEqual(extract_concentration("The Most Wanted Parfum Intense"), "parfum")

    def test_spanish_sabina(self):
        self.assertEqual(extract_concentration("Agua de Perfume"), "edp")
        self.assertEqual(extract_concentration("Agua de Colonia"), "edc")
        self.assertEqual(extract_concentration("Extracto de Perfume"), "extrait")

    def test_bare_parfum_spray_and_generic_rejected(self):
        self.assertEqual(extract_concentration("Azzaro The Most Wanted Parfum Spray"), "parfum")
        self.assertIsNone(extract_concentration("Parfum pour femme collection"))

    def test_conflicting_concentrations_none(self):
        self.assertIsNone(extract_concentration("Eau de Parfum", "Eau de Toilette"))

    def test_size_title_slug_oz(self):
        self.assertEqual(extract_size_ml("Sauvage 100 ml (man)"), 100)
        self.assertEqual(extract_size_ml("/rem-edp-vapo-30ml.aspx"), 30)
        self.assertEqual(extract_size_ml("3.4 fl oz"), 100)
        self.assertEqual(extract_size_ml(50), 50)

    def test_size_ambiguous_set_duo_none(self):
        self.assertIsNone(extract_size_ml("50 ml 100 ml"))
        self.assertIsNone(extract_size_ml("Gift set 50 ml"))
        self.assertIsNone(extract_size_ml("2 x 50 ml"))
        self.assertIsNone(extract_size_ml("no size here"))


class ProposeTests(unittest.TestCase):
    def test_unique_explicit_from_title(self):
        r = propose_match({"brand": "Azzaro", "name": "The Most Wanted Eau de Parfum Intense 50 ml"}, AZZARO)
        self.assertEqual((r["status"], r["variant_id"]), ("propose", "edp50"))

    def test_gender_suffix_and_brand_prefix(self):
        variants = [{"id": "s100", "brand": "Dior", "name": "Sauvage",
                     "concentration": "edt", "size_ml": 100}]
        r = propose_match({"brand": "Christian Dior",
                           "name": "Christian Dior Sauvage Eau de Toilette 100 ml (man)"}, variants)
        self.assertEqual(r["variant_id"], "s100")

    def test_incomplete_size_from_slug(self):
        variants = [{"id": "rem30", "brand": "Ariana Grande", "name": "R.E.M.",
                     "concentration": "edp", "size_ml": 30}]
        r = propose_match({"brand": "Ariana Grande", "name": "R.E.M. Eau de Parfum Spray",
                           "url": "https://easycosmetic.de/rem-edp-vapo-30ml.aspx?variant=1"}, variants)
        self.assertEqual(r["variant_id"], "rem30")

    def test_exact_alias_other_concentration_blocks(self):
        # titolo nudo = alias sia EDP sia EDT: mai indovinare
        r = propose_match({"brand": "Azzaro", "name": "The Most Wanted Intense",
                           "concentration": "edp", "size_ml": 50}, AZZARO)
        self.assertEqual(r["status"], "pending")
        self.assertEqual(r["reason"], "canonical_concentration_conflict")

    def test_wrong_size_is_catalog_gap_not_match(self):
        r = propose_match({"brand": "Azzaro",
                           "name": "The Most Wanted Eau de Parfum Intense 150 ml"}, AZZARO)
        self.assertEqual((r["status"], r["reason"]),
                         ("catalog_gap", "explicit_size_has_no_canonical_variant"))

    def test_unknown_fragrance_catalog_gap(self):
        r = propose_match({"brand": "X", "name": "Y Eau de Parfum 100 ml"}, AZZARO)
        self.assertEqual(r["reason"], "retailer_fragrance_not_in_catalog")

    def test_incomplete_pending(self):
        r = propose_match({"brand": "Azzaro", "name": "The Most Wanted"}, AZZARO)
        self.assertTrue(r["reason"].startswith("incomplete_identity"))

    def test_ambiguous_pending(self):
        variants = AZZARO + [dict(AZZARO[0], id="edp50b")]
        r = propose_match({"brand": "Azzaro",
                           "name": "The Most Wanted Eau de Parfum Intense 50 ml"}, variants)
        self.assertEqual(r["reason"], "ambiguous_candidates")


class TriageTests(unittest.TestCase):
    def test_dedupe_and_priority(self):
        rows = [
            {"store": "easycosmetic-de", "reason": "no_exact", "url": "https://x.de/a/"},
            {"store": "easycosmetic-de", "reason": "no_exact", "url": "https://x.de/a"},
            {"store": "sabina-es", "reason": "incomplete", "url": "https://s.es/b",
             "hole_cell": True, "variant_covered": False},
        ]
        t = triage_pending(rows)
        self.assertEqual((t["unique"], t["duplicates_skipped"]), (2, 1))
        self.assertEqual(t["priority_keys"][0], pending_key(rows[2]))

    def test_coverage_math_54_548(self):
        c = coverage_math()
        self.assertEqual((c["pct"], c["target_variants"], c["gap"]), (9.9, 329, 275))


if __name__ == "__main__":
    unittest.main()
