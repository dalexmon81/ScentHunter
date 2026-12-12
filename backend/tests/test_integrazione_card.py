import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.search.card_view import card_view, normalize_language, offer_view

class T(unittest.TestCase):
    def test_language_country_default_and_override(self):
        self.assertEqual(normalize_language(None, "LU"), "fr")
        self.assertEqual(normalize_language("de-DE", "LU"), "de")
        self.assertEqual(normalize_language("xx", "IT"), "it")
    def test_total_and_per_ml(self):
        v = offer_view({"retailer":"Parfumzentrum","price":"34.47","size_ml":100,
                        "total_price":"44.46","shipping_cost":"9.99","in_stock":True})
        self.assertEqual(v["price_per_ml"], "0.34")
        self.assertIn("Totale 44.46", v["total_label"])
    def test_unverified_never_invented(self):
        v = offer_view({"price":"50.00","size_ml":100,"total_price":None,
                        "shipping_cost":None,"in_stock":True}, "de")
        self.assertIsNone(v["total_price"]); self.assertIsNone(v["shipping_cost"])
        self.assertEqual(v["total_label"], "Versand nicht verifiziert")
    def test_free_shipping_localized(self):
        v = offer_view({"price":"45.95","size_ml":100,"total_price":"45.95",
                        "shipping_cost":"0.00","in_stock":False}, "fr")
        self.assertIn("gratuite", v["total_label"])
        self.assertEqual(v["availability_label"], "rupture de stock")
    def test_sort_by_total_unverified_last(self):
        c = card_view({}, [
            {"retailer":"B","price":"10","total_price":None,"shipping_cost":None},
            {"retailer":"A","price":"30","total_price":"39.99","shipping_cost":"9.99"},
            {"retailer":"C","price":"20","total_price":"27.99","shipping_cost":"7.99"}], None)
        self.assertEqual([o["retailer"] for o in c["offers"]], ["C","A","B"])
    def test_history_needs_3_real_points(self):
        two = {"show_chart":True,"points":2,"series":[{"day":"2026-12-10","price":"30"},{"day":"2026-12-11","price":"29"}]}
        self.assertFalse(card_view({}, [], two)["history"]["show_chart"])
        three = {"show_chart":True,"points":3,"series":two["series"]+[{"day":"2026-12-12","price":"28"}]}
        self.assertTrue(card_view({}, [], three)["history"]["show_chart"])
    def test_per_ml_hidden_without_size(self):
        self.assertIsNone(offer_view({"price":"30"})["price_per_ml"])

if __name__ == "__main__": unittest.main()
