import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.catalog.offer_dedupe import canonical_url, dedupe_offers
from app.workers.refresh_first import plan_refresh, refresh_config

NOW = datetime(2026, 12, 13, 2, 48, tzinfo=timezone.utc)

class Dedupe(unittest.TestCase):
    def test_sabina_locale_mirror(self):
        offers = [
            {"store": "Sabina", "variant_id": "v1", "price": "47.45",
             "url": "https://www.sabina.com/es/perfumes-hombre/22609-x.html",
             "captured_at": "2026-12-13T02:31:27+00:00"},
            {"store": "Sabina", "variant_id": "v1", "price": "49.35",
             "url": "https://www.sabina.com/it/profumi-da-uomo/22609-x.html",
             "captured_at": "2026-12-12T11:26:52+00:00"},
        ]
        kept, dropped = dedupe_offers(offers)
        self.assertEqual((len(kept), dropped), (1, 1))
        self.assertEqual(kept[0]["price"], "47.45")  # freshest

    def test_easycosmetic_variant_mirror(self):
        offers = [
            {"store": "Easycosmetic.de", "variant_id": "v60", "price": "76.99",
             "url": "https://www.easycosmetic.de/dior/sauvage/dior-sauvage-edt-vapo.aspx",
             "captured_at": "2026-12-12T06:34:03+00:00"},
            {"store": "Easycosmetic.de", "variant_id": "v60", "price": "76.99",
             "url": "https://www.easycosmetic.de/dior/sauvage/dior-sauvage-edt-vapo.aspx?variant=34902",
             "captured_at": "2026-12-12T06:33:52+00:00"},
        ]
        kept, dropped = dedupe_offers(offers)
        self.assertEqual((len(kept), dropped), (1, 1))

    def test_different_store_or_variant_kept(self):
        offers = [
            {"store": "Sabina", "variant_id": "v1", "url": "https://a/1", "captured_at": NOW},
            {"store": "Easycosmetic.de", "variant_id": "v1", "url": "https://b/1", "captured_at": NOW},
            {"store": "Sabina", "variant_id": "v2", "url": "https://a/2", "captured_at": NOW},
        ]
        kept, dropped = dedupe_offers(offers)
        self.assertEqual((len(kept), dropped), (3, 0))

    def test_canonical_url(self):
        self.assertEqual(
            canonical_url("https://www.sabina.com/es/perfumes/22609-x.html?utm_source=a"),
            "https://sabina.com/perfumes/22609-x.html")
        self.assertIn("variant=34902", canonical_url(
            "https://easycosmetic.de/x.aspx?variant=34902"))

def offer(slug, url, age_h, **kw):
    return {"store_slug": slug, "url": url, "status": "active",
            "captured_at": NOW - timedelta(hours=age_h), **kw}

class Refresh(unittest.TestCase):
    def test_sole_offer_urgent_first(self):
        offers = [offer("sabina-es", "https://s/1", 23),
                  offer("parfumzentrum-de", "https://p/hawas", 21, sole_offer=True)]
        plan = plan_refresh(offers, now=NOW, config=refresh_config({}))
        self.assertEqual(plan["selected"][0]["url"], "https://p/hawas")

    def test_edf_within_urgent(self):
        offers = [offer("sabina-es", "https://s/late", 20.5),
                  offer("easycosmetic-de", "https://e/early", 23.5)]
        plan = plan_refresh(offers, now=NOW, config=refresh_config({}))
        self.assertEqual(plan["selected"][0]["url"], "https://e/early")

    def test_attempt_backoff(self):
        offers = [offer("sabina-es", "https://s/1", 21,
                        last_attempt_at=NOW - timedelta(minutes=10))]
        plan = plan_refresh(offers, now=NOW, config=refresh_config({}))
        self.assertEqual(plan["selected"], [])
        self.assertEqual(plan["counts"]["attempt_backoff"], 1)

    def test_backoff_overridden_last_hour(self):
        offers = [offer("sabina-es", "https://s/1", 23.5,
                        last_attempt_at=NOW - timedelta(minutes=10))]
        plan = plan_refresh(offers, now=NOW, config=refresh_config({}))
        self.assertEqual(len(plan["selected"]), 1)

if __name__ == "__main__":
    unittest.main()
