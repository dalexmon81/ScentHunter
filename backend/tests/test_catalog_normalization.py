"""Regression tests for canonical fragrance identity normalization.

The implementation lives in app.catalog.normalization. This suite is kept
under backend/tests so the existing project test discovery remains canonical.
"""
import unittest

from app.catalog.normalization import (
    build_identity,
    extract_concentration,
    extract_format_flags,
    extract_size_from_text,
    normalize_brand,
    normalize_fragrance_name,
    normalize_gtin,
    normalize_retailer_product_id,
    normalize_text,
    parse_gtin,
)


class NormalizationTests(unittest.TestCase):
    def test_unicode_and_punctuation(self):
        self.assertEqual(normalize_text("  L’Homme Édition! "), "l homme edition")

    def test_curated_brand_aliases_are_exact(self):
        self.assertEqual(normalize_brand("Christian Dior"), "dior")
        self.assertEqual(normalize_brand("Dior"), "dior")
        self.assertEqual(normalize_brand("Nishane Istanbul"), "nishane")
        self.assertEqual(normalize_brand("Emporio Armani"), "emporio armani")

    def test_concentration_is_explicit_and_distinct(self):
        self.assertEqual(extract_concentration("Sauvage Eau de Parfum"), "edp")
        self.assertEqual(extract_concentration("Sauvage EDT"), "edt")
        self.assertIsNone(extract_concentration("Sauvage"))

    def test_bare_parfum_before_spray_or_vapo_is_concentration(self):
        # Easycosmetic titles: "Azzaro The Most Wanted Parfum Spray" /
        # "... Parfum Vapo" stayed pending incomplete_variant_identity
        # because bare "parfum" was only accepted at the very end.
        self.assertEqual(
            extract_concentration("Azzaro The Most Wanted Parfum Spray"), "parfum")
        self.assertEqual(
            extract_concentration("Azzaro The Most Wanted Parfum Vapo"), "parfum")
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum Spray"),
            "the most wanted")
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum Vapo"),
            "the most wanted")
        # Parfumzentrum titles: "... Parfum 50 ml (man)" raised
        # retailer_identity_metadata_conflict:fragrance because volume
        # stripping left "parfum man" and "parfum" stayed in the name.
        self.assertEqual(
            extract_concentration("Azzaro The Most Wanted Parfum 50 ml (man)"),
            "parfum",
        )
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum 50 ml (man)"),
            "the most wanted man",
        )
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Parfum Intense"),
            "the most wanted",
        )
        # Generic use stays unknown / kept in the name.
        self.assertIsNone(extract_concentration("Parfum für Herren"))
        self.assertEqual(
            normalize_fragrance_name("Parfum d'Empire Ambre Russe"),
            "parfum d empire ambre russe")

    def test_only_ml_size_is_extracted_from_text(self):
        self.assertEqual(extract_size_from_text("Sauvage EDP 100 ml"), 100)
        self.assertIsNone(extract_size_from_text("Sauvage EDP 3.4 oz"))

    def test_sellable_format_is_separate(self):
        flags = extract_format_flags("Sauvage Eau de Parfum Tester")
        self.assertTrue(flags["is_tester"])
        self.assertFalse(flags["is_refill"])
        self.assertFalse(flags["is_gift_set"])
        regular = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDP 100 ml")
        tester = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDP 100 ml Tester")
        self.assertNotEqual(regular.canonical_key, tester.canonical_key)

    def test_concentration_size_and_format_generate_distinct_keys(self):
        edp_100 = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDP 100 ml")
        edt_100 = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDT 100 ml")
        edp_60 = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDP 60 ml")
        refill = build_identity(brand="Dior", fragrance_name="Sauvage", title="Sauvage EDP 100 ml Refill")
        self.assertEqual(len({edp_100.canonical_key, edt_100.canonical_key, edp_60.canonical_key, refill.canonical_key}), 4)

    def test_model_numbers_are_not_removed_as_size(self):
        self.assertEqual(normalize_fragrance_name("No. 5 Eau de Parfum 100 ml"), "no 5")
        self.assertEqual(normalize_fragrance_name("212 VIP Eau de Toilette 100 ml"), "212 vip")

    def test_unknown_format_is_not_regular(self):
        known = build_identity(brand="Dior", fragrance_name="Sauvage")
        regular = build_identity(brand="Dior", fragrance_name="Sauvage", is_tester=False, is_refill=False, is_gift_set=False, is_mini=False)
        self.assertNotEqual(known.canonical_key, regular.canonical_key)


    def test_gtin_normalization_validates_check_digit_and_preserves_zeroes(self):
        self.assertEqual(normalize_gtin("3348901368247"), "3348901368247")
        self.assertEqual(normalize_gtin("3 348901 368247"), "3348901368247")
        self.assertEqual(normalize_gtin("036000291452"), "036000291452")
        self.assertIsNone(normalize_gtin("3348901368248"))
        self.assertIsNone(normalize_gtin("1234567"))
        self.assertIsNone(normalize_gtin("ABC3348901368247"))



    def test_concentration_aliases_cover_six_markets_without_guessing(self):
        cases = {
            "Eau de Parfum": ("edp", None),
            "Eau de Toilette": ("edt", None),
            "Eau de Cologne": ("edc", None),
            "Extrait de Parfum": ("extrait", None),
            "Estratto di profumo": ("extrait", "IT"),
            "Acqua di profumo": ("edp", "IT"),
            "Acqua di toilette": ("edt", "IT"),
            "Acqua di colonia": ("edc", "IT"),
            "Parfum Extrakt": ("extrait", "DE"),
            "Parfum Extract": ("extrait", "NL"),
            "Eau Fraîche": ("eau_fraiche", "FR"),
            "Dior Sauvage Parfum 60 ml": ("parfum", None),
        }
        for source, (expected, market) in cases.items():
            with self.subTest(source=source, market=market):
                self.assertEqual(extract_concentration(source, market=market), expected)
        self.assertIsNone(extract_concentration("Parfum d'Empire"))
        self.assertIsNone(extract_concentration("Sauvage Intense"))

    def test_fragrance_names_keep_eau_and_parfum_brand_phrases(self):
        self.assertEqual(normalize_fragrance_name("L'Eau d'Issey Eau de Toilette 100ml"), "l eau d issey")
        self.assertEqual(normalize_fragrance_name("Parfum d'Empire Ambre Russe"), "parfum d empire ambre russe")
        self.assertEqual(normalize_fragrance_name("No. 5 EDP 50ml"), "no 5")

    def test_metric_size_units_are_converted_only_when_exact(self):
        self.assertEqual(extract_size_from_text("Sauvage 100ml"), 100)
        self.assertEqual(extract_size_from_text("Sauvage 10 cl"), 100)
        self.assertEqual(extract_size_from_text("Sauvage 0.1 L"), 100)
        self.assertEqual(extract_size_from_text("Sauvage 3.4 fl oz"), 100)
        self.assertEqual(extract_size_from_text("Sauvage 1.7 fluid ounces"), 50)
        self.assertEqual(extract_size_from_text("Sauvage 1 fl oz"), 30)
        self.assertIsNone(extract_size_from_text("Sauvage 3.4 oz"))
        self.assertIsNone(extract_size_from_text("Sauvage 50 ml + 50 ml"))

    def test_multipacks_are_not_collapsed_into_single_bottle_sizes(self):
        flags = extract_format_flags("Dior Sauvage 2 x 50 ml gift set")
        self.assertTrue(flags["is_multi_pack"])
        self.assertTrue(flags["is_gift_set"])
        identity = build_identity(
            brand="Dior", fragrance_name="Sauvage",
            title="Dior Sauvage EDP 2x50ml",
        )
        self.assertIsNone(identity.size_ml)
        self.assertTrue(identity.is_multi_pack)
        self.assertIn("multi_pack", identity.canonical_key)
        self.assertTrue(extract_format_flags("Dior Sauvage gift set of 2")["is_multi_pack"])
        self.assertTrue(extract_format_flags("Dior Sauvage 2 pack")["is_multi_pack"])
        self.assertIsNone(extract_size_from_text("Dior Sauvage pack of 2 50 ml"))

    def test_canonical_key_is_versioned_and_unknowns_remain_explicit(self):
        identity = build_identity(
            brand="Christian Dior", fragrance_name="Sauvage",
            title="Sauvage Eau de Parfum 100 ml",
        )
        self.assertTrue(identity.canonical_key.startswith("v2|dior|sauvage|edp|100|"))
        unknown = build_identity(brand="Dior", fragrance_name="Sauvage")
        self.assertIn("|unknown|unknown|", unknown.canonical_key)

    def test_gtin_parser_preserves_source_and_explains_invalid_values(self):
        valid = parse_gtin("3 348901 368247")
        self.assertTrue(valid.valid)
        self.assertEqual(valid.source_value, "3 348901 368247")
        self.assertEqual(valid.normalized_gtin, "3348901368247")
        invalid = parse_gtin("3348901368248")
        self.assertFalse(invalid.valid)
        self.assertEqual(invalid.reason, "invalid_gtin_check_digit")

    def test_retailer_ids_are_opaque_case_sensitive_and_not_gtins(self):
        self.assertEqual(normalize_retailer_product_id("  AbC-001  "), "AbC-001")
        self.assertEqual(normalize_retailer_product_id("000123"), "000123")
        self.assertIsNone(normalize_retailer_product_id(True))
        self.assertNotEqual(
            normalize_retailer_product_id("000123"),
            normalize_gtin("00000000000123"),
        )


    def test_concentration_and_volume_matrix_for_all_six_markets(self):
        market_cases = {
            "LU": ("Eau de Parfum", "edp"),
            "BE": ("Eau de Toilette", "edt"),
            "FR": ("Eau de Cologne", "edc"),
            "DE": ("Parfum Extrakt", "extrait"),
            "IT": ("Acqua di profumo", "edp"),
            "NL": ("Parfum Extract", "extrait"),
        }
        for market, (source, expected) in market_cases.items():
            with self.subTest(market=market, source=source):
                self.assertEqual(extract_concentration(source, market=market), expected)

        for source, expected in (
            ("100 ml", 100), ("10 cl", 100), ("0.1 L", 100),
            ("100 millilitres", 100), ("100 milliliters", 100),
        ):
            with self.subTest(volume=source):
                self.assertEqual(extract_size_from_text(source), expected)
        for source, expected in (("3.4 fl oz", 100), ("3,4 fl oz", 100), ("1.7 fluid ounces", 50), ("1 fl oz", 30)):
            with self.subTest(volume=source):
                self.assertEqual(extract_size_from_text(source), expected)
        self.assertIsNone(extract_size_from_text("3.4 oz"))

    def test_original_source_title_is_not_replaced_by_normalized_identity(self):
        source_title = "L’Eau d’Issey Eau de Toilette 100 ml — Édition"
        identity = build_identity(
            brand="Issey Miyake", fragrance_name=source_title,
            title=source_title, market="FR",
        )
        self.assertEqual(identity.fragrance, "l eau d issey edition")
        self.assertNotEqual(identity.fragrance, source_title)

if __name__ == "__main__":
    unittest.main()


class SpanishConcentrationTests(unittest.TestCase):
    def test_sabina_spanish_concentration_field_values(self):
        # Sabina (ES) explicit field / titles in Spanish stayed
        # incomplete: none of these phrases were recognised.
        self.assertEqual(extract_concentration("Agua de Perfume"), "edp")
        self.assertEqual(extract_concentration("Agua de Colonia"), "edc")
        self.assertEqual(extract_concentration("Extracto de Perfume"), "extrait")
        self.assertEqual(extract_concentration("Perfume"), "parfum")
        self.assertEqual(
            extract_concentration("The Most Wanted Perfume Spray"), "parfum")
        self.assertEqual(
            normalize_fragrance_name("The Most Wanted Perfume Spray"),
            "the most wanted")
        # Generic Spanish use inside a name stays unknown.
        self.assertIsNone(extract_concentration("Perfume para hombre"))
