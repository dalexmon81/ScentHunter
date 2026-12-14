import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from app.search.pricing import price_per_ml, shipping_for, enrich_offer
from app.catalog.gtin_enrichment import extract_gtin_candidates, gs1_valid
from pending_diagnosis import diagnose

class Pricing(unittest.TestCase):
    def test_per_ml(self):
        self.assertEqual(price_per_ml("54.99", 100), "0.550")
        self.assertIsNone(price_per_ml("54.99", None))
        self.assertIsNone(price_per_ml("0", 100))
    def test_shipping_verified_de(self):
        r = shipping_for("parfumzentrum-de", "DE", "37.98")
        self.assertEqual((r["shipping_cost"], r["total_price"]), ("4.99", "42.97"))
        r = shipping_for("parfumzentrum-de", "DE", "120")
        self.assertEqual(r["total_price"], "120.00")
    def test_shipping_unverified_never_invented(self):
        for slug, dest, price in [("parfumzentrum-de","CH","37.98"),
                                  ("easycosmetic-de","DE","54.99"),
                                  ("sabina-es","CH","30")]:
            r = shipping_for(slug, dest, price)
            self.assertIsNone(r["total_price"]); self.assertEqual(r["shipping_status"], "unverified")
    def test_easycosmetic_verified(self):
        for dest, cost in [("LU","7.99"),("BE","7.99"),("NL","7.99"),
                           ("FR","7.99"),("IT","9.99"),("AT","4.99")]:
            r = shipping_for("easycosmetic-de", dest, "50")
            self.assertEqual(r["shipping_cost"], cost, dest)
        self.assertEqual(shipping_for("easycosmetic-de","LU","50")["total_price"], "57.99")
    def test_sabina_below_and_above_39(self):
        r = shipping_for("sabina-es","LU","30")
        self.assertEqual((r["shipping_cost"], r["total_price"]), ("7.50", "37.50"))
        self.assertEqual(shipping_for("sabina-es","ES","54.10")["total_price"], "54.10")
        # Gratis solo sopra 39: a 39 esatti si paga ancora 7,50.
        self.assertEqual(shipping_for("sabina-es","ES","39")["shipping_cost"], "7.50")
    def test_parfumzentrum_countries_and_free_everywhere(self):
        for dest, cost in [("LU","9.99"),("FR","10.99"),("BE","12.20"),
                           ("IT","12.90"),("DE","4.99")]:
            r = shipping_for("parfumzentrum-de", dest, "50")
            self.assertEqual(r["shipping_cost"], cost, dest)
        # Gratis >=99 ovunque, anche destinazione senza costo sotto soglia.
        self.assertEqual(shipping_for("parfumzentrum-de","NL","99")["total_price"], "99.00")
        self.assertEqual(shipping_for("parfumzentrum-de","LU","120")["shipping_cost"], "0.00")
    def test_enrich(self):
        o = enrich_offer({"price":"43.98","size_ml":100,"shipping_cost":None},
                         "parfumzentrum-de", "DE")
        self.assertEqual(o["price_per_ml"], "0.440"); self.assertEqual(o["total_price"], "48.97")

class Gtin(unittest.TestCase):
    def test_gs1(self):
        self.assertTrue(gs1_valid("4006381333931")); self.assertFalse(gs1_valid("4006381333932"))
    def test_extract_explicit_only(self):
        c = extract_gtin_candidates({"gtin13": "4006381333931", "sku": "1234567890123"})
        self.assertEqual([x["gtin"] for x in c], ["4006381333931"])
        self.assertEqual(extract_gtin_candidates("Profumo 100 ml 4006381333931"), [])
        c = extract_gtin_candidates("<p>EAN: 4006381333931</p>")
        self.assertEqual(len(c), 1)

class Pending(unittest.TestCase):
    def test_groups(self):
        rows = [{"reason":"no_exact_canonical_name_and_brand_match","store":"sabina-es","title":"X","url":"u"}]*2 + \
               [{"reason":"canonical_product_has_no_declared_variants","store":"easycosmetic-de","title":"Y","url":"u"}]
        d = diagnose(rows)
        self.assertEqual(d["total_pending"], 3)
        self.assertEqual(d["groups"][0]["class"], "fixable_matching")
        self.assertEqual(d["groups"][1]["class"], "catalog_gap")

if __name__ == "__main__":
    unittest.main()
