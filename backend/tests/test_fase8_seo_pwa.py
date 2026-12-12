import json, sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.seo.i18n import normalize_language, disclosure, LANGUAGES
from app.seo.seo import seo_page, sitemap_xml, variant_slug, gtin_valid

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
VAR = {"brand": "French Avenue", "name": "Liquid Brun",
       "concentration": "Eau de Parfum", "size_ml": 100, "gtin": None}
FRESH = {"price": "34.47", "currency": "EUR", "availability": "in_stock",
         "url": "https://example.de/x", "captured_at": NOW - timedelta(hours=2)}
STALE = {**FRESH, "captured_at": NOW - timedelta(hours=30)}

class TestI18n(unittest.TestCase):
    def test_languages_and_defaults(self):
        self.assertEqual(normalize_language("fr-BE"), "fr")
        self.assertEqual(normalize_language(None, "LU"), "fr")
        self.assertEqual(normalize_language("xx", "IT"), "it")
        self.assertEqual(normalize_language(None), "it")
    def test_disclosure_all_languages(self):
        for lang in LANGUAGES:
            self.assertIn("commission", disclosure(lang).lower().replace("provision", "commission").replace("commissie", "commission"))

class TestSeo(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(variant_slug(VAR), "french-avenue-liquid-brun-eau-de-parfum-100ml")
    def test_fresh_indexable_with_structured_data(self):
        p = seo_page("https://scenthunter.fly.dev", VAR, [FRESH], "it", NOW)
        self.assertTrue(p["indexable"]); self.assertEqual(p["robots"], "index,follow")
        self.assertIn("34.47", p["description"])
        self.assertEqual(p["structured_data"]["offers"]["lowPrice"], "34.47")
        self.assertEqual(set(p["hreflang"]), {"it","fr","de","en","nl"})
        self.assertNotIn("gtin13", p["structured_data"])  # GTIN assente: mai inventato
    def test_stale_noindex_no_price(self):
        p = seo_page("https://scenthunter.fly.dev", VAR, [STALE], "de", NOW)
        self.assertFalse(p["indexable"]); self.assertIsNone(p["structured_data"])
        self.assertNotIn("34.47", p["description"])
    def test_gtin_only_if_gs1_valid(self):
        self.assertTrue(gtin_valid("4006381333931"))
        self.assertFalse(gtin_valid("6291108730001"))  # fixture Notino: non valido
        p = seo_page("https://x.example", {**VAR, "gtin": "4006381333931"}, [FRESH], "en", NOW)
        self.assertEqual(p["structured_data"]["gtin13"], "4006381333931")
    def test_sitemap_only_indexable(self):
        xml = sitemap_xml("https://scenthunter.fly.dev",
                          [(VAR, [FRESH]), ({**VAR, "name": "Altro"}, [STALE])], NOW)
        self.assertIn("liquid-brun", xml); self.assertNotIn("altro", xml)
        self.assertIn('hreflang="fr"', xml); self.assertIn("<lastmod>2026-12-12</lastmod>", xml)

class TestPwa(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[2]
    def test_manifest_valid_installable(self):
        m = json.loads((self.ROOT / "frontend/manifest.webmanifest").read_text())
        self.assertEqual(m["display"], "standalone")
        sizes = {i["sizes"] for i in m["icons"]}
        self.assertTrue({"192x192", "512x512"} <= sizes)
    def test_service_worker_never_caches_api_prices(self):
        sw = (self.ROOT / "frontend/service-worker.js").read_text()
        self.assertIn('startsWith("/api/")', sw)
        self.assertIn("offline", sw)
        self.assertNotIn("c.put(e.request", sw.split('isApi')[0])
    def test_config_disabled_by_default(self):
        c = json.loads((self.ROOT / "config/seo_pwa.example.json").read_text())
        self.assertFalse(c["enabled"]); self.assertFalse(c["pwa"]["enabled"])
        self.assertFalse(c["pwa"]["push_alerts"])

if __name__ == "__main__":
    unittest.main()
