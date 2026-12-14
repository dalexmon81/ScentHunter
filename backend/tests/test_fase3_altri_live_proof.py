import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.fase3_altri_live_proof import (
    ActivationEvidence, ProofPlan, activation_blockers, evaluate_proof,
    gs1_valid, stop_decision, validate_offer)

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)

def offer(store="orioudh", variant=111, **kw):
    host = "www.orioudh.com" if store == "orioudh" else "www.parfumcity.nl"
    o = {"product_url": f"https://{host}/products/liquid-brun?variant={variant}",
         "variant_id": str(variant), "price": "34.99", "currency": "EUR",
         "currency_explicit": True, "availability_signals": ["in_stock"],
         "brand": "French Avenue", "fragrance": "Liquid Brun",
         "concentration": "Eau de Parfum", "size_ml": 100,
         "captured_at": (NOW - timedelta(hours=1)).isoformat()}
    o.update(kw); return o

class TestFase3Altri(unittest.TestCase):
    def test_valid_orioudh_and_parfumcity(self):
        self.assertEqual(validate_offer("orioudh", offer(), now=NOW), [])
        self.assertEqual(validate_offer("parfumcity-nl", offer("parfumcity-nl"), now=NOW), [])
    def test_variant_required_and_mismatch(self):
        o = offer(); o["product_url"] = "https://www.orioudh.com/products/x"
        self.assertIn("shopify_variant_id_required", validate_offer("orioudh", o, now=NOW))
        self.assertIn("variant_id_mismatch",
                      validate_offer("orioudh", offer(variant_id="999"), now=NOW))
    def test_availability_conflict_rejected(self):
        o = offer(availability_signals=["in_stock", "out_of_stock"])
        self.assertIn("availability_ambiguous", validate_offer("orioudh", o, now=NOW))
    def test_host_eur_stale(self):
        o = offer(); o["product_url"] = "https://evil.example/p?variant=1"
        self.assertIn("host_not_allowlisted", validate_offer("orioudh", o, now=NOW))
        self.assertIn("eur_not_explicit",
                      validate_offer("orioudh", offer(currency_explicit=False), now=NOW))
        stale = offer(captured_at=(NOW - timedelta(hours=25)).isoformat())
        self.assertIn("offer_stale_24h", validate_offer("orioudh", stale, now=NOW))
    def test_gtin_rules(self):
        self.assertTrue(gs1_valid("4006381333931"))
        bad = offer(gtin="6291108730001", gtin_source="jsonld")
        self.assertIn("gtin_not_gs1_valid", validate_offer("orioudh", bad, now=NOW))
        sku = offer(gtin="4006381333931", gtin_source="sku")
        self.assertIn("gtin_source_not_explicit", validate_offer("orioudh", sku, now=NOW))
    def test_proof_pass_and_missing_required(self):
        offers = [offer(variant=1), offer(variant=2, fragrance="Hawas Kobra", brand="Rasasi"),
                  offer(variant=3, fragrance="The Most Wanted", brand="Azzaro")]
        res = evaluate_proof("orioudh", offers, now=NOW)
        self.assertTrue(res.passed); self.assertEqual(res.valid_offers, 3)
        res2 = evaluate_proof("orioudh", offers[1:], now=NOW)
        self.assertFalse(res2.passed); self.assertIn("liquid_brun_missing", res2.blockers)
    def test_duplicate_and_unknown(self):
        res = evaluate_proof("parfumcity-nl", [offer("parfumcity-nl")] * 3, now=NOW)
        self.assertFalse(res.passed)
        self.assertEqual(evaluate_proof("deloox", [], now=NOW).blockers, ["unknown_retailer"])
    def test_activation_blockers(self):
        offers = [offer(variant=i) for i in (1, 2, 3)]
        proof = evaluate_proof("orioudh", offers, now=NOW)
        self.assertTrue(activation_blockers("orioudh", ActivationEvidence(), proof))
        ev = ActivationEvidence("feed", "2026-12-12", shipping_unverified_declared=True)
        self.assertEqual(activation_blockers("orioudh", ev, proof), [])
        # proof of other store never activates this one
        self.assertIn("live_proof_not_passed",
                      activation_blockers("parfumcity-nl", ev, proof))
    def test_plan_clamped_and_stop(self):
        p = ProofPlan(max_queries=99, max_product_pages=99, delay_seconds=0.1,
                      blocked_cooldown_hours=1).clamped()
        self.assertEqual((p.max_queries, p.max_product_pages), (5, 10))
        self.assertGreaterEqual(p.delay_seconds, 2.0)
        self.assertGreaterEqual(p.blocked_cooldown_hours, 6.0)
        self.assertEqual(stop_decision(429), "stop_blocked_cooldown_6h")
        self.assertEqual(stop_decision(503), "stop_retailer_error")
        self.assertEqual(stop_decision(200), "continue")

if __name__ == "__main__":
    unittest.main()
