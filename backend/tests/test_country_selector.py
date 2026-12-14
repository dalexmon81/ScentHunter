import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.search.pricing import (SUPPORTED_COUNTRIES, normalize_country,
    detect_country, shipping_for, enrich_offer, sort_offers_by_total)

class Country(unittest.TestCase):
    def test_supported(self):
        self.assertEqual(SUPPORTED_COUNTRIES, ("LU","BE","FR","DE","IT","NL"))
    def test_normalize(self):
        self.assertEqual(normalize_country("fr"), "FR")
        self.assertEqual(normalize_country("XX"), "LU")
        self.assertEqual(normalize_country(None), "LU")
        self.assertEqual(normalize_country(""), "LU")
    def test_detect_header_first(self):
        self.assertEqual(detect_country({"CF-IPCountry": "IT"}, "fr-LU"), "IT")
        self.assertEqual(detect_country({"cf-ipcountry": "XX"}, "de-DE,de;q=0.9"), "DE")
    def test_detect_language(self):
        self.assertEqual(detect_country({}, "fr-LU,fr;q=0.9"), "LU")
        self.assertEqual(detect_country({}, "nl-NL"), "NL")
        self.assertEqual(detect_country({}, "en-US"), "LU")
        self.assertEqual(detect_country(), "LU")
    def test_parfumzentrum_nl(self):
        r = shipping_for("parfumzentrum-de", "NL", "50")
        self.assertEqual((r["shipping_cost"], r["total_price"]), ("12.20", "62.20"))
        self.assertEqual(shipping_for("parfumzentrum-de", "NL", "99")["total_price"], "99.00")
    def test_total_changes_with_country(self):
        o = {"price": "50", "size_ml": 100, "shipping_cost": None}
        self.assertEqual(enrich_offer(o, "parfumzentrum-de", "LU")["total_price"], "59.99")
        self.assertEqual(enrich_offer(o, "parfumzentrum-de", "DE")["total_price"], "54.99")
        self.assertEqual(enrich_offer(o, "easycosmetic-de", "LU")["total_price"], "57.99")
    def test_sort_by_total_unverified_last(self):
        offers = [
            {"store": "a", "price": "40", "total_price": None},
            {"store": "b", "price": "50", "total_price": "54.99"},
            {"store": "c", "price": "45", "total_price": "52.50"},
        ]
        self.assertEqual([o["store"] for o in sort_offers_by_total(offers)],
                         ["c", "b", "a"])
    def test_unverified_never_invented(self):
        # Solo combinazioni davvero senza regola verificata: totale None.
        for slug, dest, price in [("easycosmetic-de", "DE", "54.99"),
                                  ("sabina-es", "CH", "30"),
                                  ("parfumzentrum-de", "CH", "37.98"),
                                  ("notino-de", "LU", "50")]:
            r = shipping_for(slug, dest, price)
            self.assertIsNone(r["total_price"], (slug, dest))
            self.assertIsNone(r["shipping_cost"], (slug, dest))
            self.assertEqual(r["shipping_status"], "unverified")
            self.assertEqual(r["shipping_label"], "spedizione non verificata")
        # Parfumzentrum NL NON e' piu' non verificata: 12,20 verificata
        # da screenshot Piero 2026-12-12, quindi 37,98+12,20=50,18 e'
        # un totale verificato, non inventato (vecchio test integrity stale).
        r = shipping_for("parfumzentrum-de", "NL", "37.98")
        self.assertEqual((r["shipping_cost"], r["total_price"],
                          r["shipping_status"]),
                         ("12.20", "50.18", "verified_rule"))

if __name__ == "__main__":
    unittest.main()
