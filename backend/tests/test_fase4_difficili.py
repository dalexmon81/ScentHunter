import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.fase4_difficili import (
    ActivationEvidence, ProofPlan, activation_blockers, evaluate_proof,
    gs1_valid, stop_decision, validate_offer)

NOW = datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc)
def ts(hours_ago=1):
    return (NOW - timedelta(hours=hours_ago)).isoformat()
def offer(slug, url, brand="French Avenue", fragrance="Liquid Brun", **kw):
    routes = {"notino-de": "api_sh", "bplatz": "feed", "deloox-de": "feed"}
    base = dict(product_url=url, route=routes[slug], price="34.47",
                currency="EUR", currency_explicit=True,
                availability="in_stock", brand=brand, fragrance=fragrance,
                concentration="Eau de Parfum", size_ml=100, captured_at=ts())
    if slug == "notino-de":
        base["provider_fetched_at"] = ts()
    base.update(kw)
    return base
def trio(slug, host):
    return [offer(slug, f"https://{host}/liquid-brun"),
            offer(slug, f"https://{host}/hawas", "Rasasi", "Hawas Kobra"),
            offer(slug, f"https://{host}/lattafa", "Lattafa", "Khamrah")]

class Fase4Test(unittest.TestCase):
    def test_plan_clamped(self):
        p = ProofPlan(max_queries=99, max_product_pages=99,
                      delay_seconds=0.1, blocked_cooldown_hours=1).clamped()
        self.assertEqual((p.max_queries, p.max_product_pages), (5, 10))
        self.assertGreaterEqual(p.delay_seconds, 2.0)
        self.assertGreaterEqual(p.blocked_cooldown_hours, 6.0)
    def test_notino_proof_pass(self):
        r = evaluate_proof("notino-de", trio("notino-de", "www.notino.de"), now=NOW)
        self.assertTrue(r.passed, r)
    def test_notino_scraping_route_rejected(self):
        o = offer("notino-de", "https://www.notino.de/x",
                  route="respectful_scraping_documented")
        self.assertIn("route_not_authorized_for_retailer",
                      validate_offer("notino-de", o, now=NOW))
    def test_notino_provider_stale_12h(self):
        o = offer("notino-de", "https://www.notino.de/x",
                  provider_fetched_at=ts(13))
        self.assertIn("provider_fetched_at_stale_12h",
                      validate_offer("notino-de", o, now=NOW))
    def test_notino_source_updated_at_unexpected(self):
        o = offer("notino-de", "https://www.notino.de/x",
                  source_updated_at=ts())
        self.assertIn("api_sh_source_updated_at_unexpected",
                      validate_offer("notino-de", o, now=NOW))
    def test_bplatz_arabic_pass_designer_rejected(self):
        r = evaluate_proof("bplatz", trio("bplatz", "www.bplatz.com"), now=NOW)
        self.assertTrue(r.passed, r)
        dior = offer("bplatz", "https://www.bplatz.com/sauvage",
                     "Dior", "Sauvage")
        self.assertIn("bplatz_non_arabic_brand",
                      validate_offer("bplatz", dior, now=NOW))
    def test_deloox_scraping_always_rejected(self):
        o = offer("deloox-de", "https://www.deloox.de/x",
                  route="respectful_scraping_documented")
        self.assertIn("route_not_authorized_for_retailer",
                      validate_offer("deloox-de", o, now=NOW))
        r = evaluate_proof("deloox-de", trio("deloox-de", "www.deloox.de"), now=NOW)
        self.assertTrue(r.passed, r)
    def test_activation_gates_per_retailer(self):
        proof = evaluate_proof("notino-de", trio("notino-de", "www.notino.de"), now=NOW)
        ev = ActivationEvidence(authorized_route="api_sh",
                                robots_terms_checked_on="2026-12-12",
                                shipping_unverified_declared=True)
        self.assertIn("api_sh_terms_not_confirmed_written",
                      activation_blockers("notino-de", ev, proof))
        ev.api_sh_terms_confirmed_written_on = "2026-12-12"
        self.assertEqual(activation_blockers("notino-de", ev, proof), [])
        proof_b = evaluate_proof("bplatz", trio("bplatz", "www.bplatz.com"), now=NOW)
        ev_b = ActivationEvidence(authorized_route="feed",
                                  robots_terms_checked_on="2026-12-12",
                                  shipping_unverified_declared=True)
        self.assertIn("bplatz_arabic_sample_not_verified",
                      activation_blockers("bplatz", ev_b, proof_b))
        proof_d = evaluate_proof("deloox-de", trio("deloox-de", "www.deloox.de"), now=NOW)
        ev_d = ActivationEvidence(authorized_route="feed",
                                  robots_terms_checked_on="2026-12-12",
                                  shipping_unverified_declared=True,
                                  anti_bot_bypass_used=True)
        blockers = activation_blockers("deloox-de", ev_d, proof_d)
        self.assertIn("anti_bot_bypass_forbidden", blockers)
        self.assertIn("deloox_agreement_reference_missing", blockers)
    def test_gtin_and_stop(self):
        self.assertFalse(gs1_valid("6291108730001"))  # fixture non valida
        o = offer("bplatz", "https://www.bplatz.com/x",
                  gtin="6291108730001", gtin_source="api")
        self.assertIn("gtin_not_gs1_valid", validate_offer("bplatz", o, now=NOW))
        self.assertEqual(stop_decision(403), "stop_blocked_cooldown_6h")
        self.assertEqual(stop_decision(429), "stop_blocked_cooldown_6h")
        self.assertEqual(stop_decision(200), "continue")
    def test_stale_and_ambiguous(self):
        o = offer("deloox-de", "https://www.deloox.de/x", captured_at=ts(25),
                  availability_signals=["in_stock", "out_of_stock"])
        reasons = validate_offer("deloox-de", o, now=NOW)
        self.assertIn("captured_at_stale_24h", reasons)
        self.assertIn("availability_ambiguous", reasons)

if __name__ == "__main__":
    unittest.main()
