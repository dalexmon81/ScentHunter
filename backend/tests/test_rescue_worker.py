"""Fase 1 rescue-in-worker tests: pure logic, no DB, no network."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.workers.rescue_pass import rescue_config, run_rescue_pass  # noqa: E402

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
VARIANTS = [
    {"id": "v-sauvage-edp-100", "brand": "Dior", "name": "Sauvage",
     "concentration": "eau de parfum", "size_ml": 100},
    {"id": "v-azzaro-edp-intense-50", "brand": "Azzaro",
     "name": "The Most Wanted Intense", "concentration": "eau de parfum",
     "size_ml": 50},
    {"id": "v-azzaro-parfum-intense-50", "brand": "Azzaro",
     "name": "The Most Wanted Intense", "concentration": "parfum",
     "size_ml": 50},
]
ROW = {"store": "easycosmetic-de", "sku": "EC-1", "brand": "Christian Dior",
       "name": "Christian Dior Sauvage Eau de Parfum (man) 100 ml",
       "url": "https://www.easycosmetic.de/sauvage-edp-100ml",
       "reason": "no_exact_catalog_variant", "variant_covered": False}


def cfg(**kw):
    base = {"enabled": True, "max_pending": 50, "max_seconds": 60}
    base.update(kw)
    return base


class RescuePassTests(unittest.TestCase):
    def test_dry_run_proposes_never_promotes(self):
        out = run_rescue_pass([ROW], VARIANTS, config=cfg(), now=NOW)
        self.assertEqual((out["proposed"], out["promoted"]), (1, 0))
        self.assertTrue(out["dry_run"])

    def test_gate_is_only_promotion_path(self):
        calls = []
        out = run_rescue_pass(
            [ROW], VARIANTS, config=cfg(), now=NOW,
            gate=lambda r, p: calls.append(p["variant_id"]) or True)
        self.assertEqual(out["promoted"], 1)
        self.assertEqual(calls, ["v-sauvage-edp-100"])

    def test_gate_reject_and_error_counted_not_raised(self):
        out = run_rescue_pass([ROW], VARIANTS, config=cfg(), now=NOW,
                              gate=lambda r, p: False)
        self.assertEqual((out["promoted"], out["gate_rejected"]), (0, 1))
        def boom(r, p):
            raise RuntimeError("db down")
        out = run_rescue_pass([ROW], VARIANTS, config=cfg(), now=NOW, gate=boom)
        self.assertEqual((out["promoted"], out["gate_errors"]), (0, 1))

    def test_edp_intense_never_matches_parfum_intense(self):
        row = {"store": "sabina-es", "sku": "S-1", "brand": "Azzaro",
               "name": "The Most Wanted Eau de Parfum Intense 50 ml",
               "reason": "incomplete_retailer_facts"}
        seen = []
        run_rescue_pass([row], VARIANTS, config=cfg(), now=NOW,
                        gate=lambda r, p: seen.append(p["variant_id"]) or True)
        self.assertEqual(seen, ["v-azzaro-edp-intense-50"])

    def test_ambiguous_and_catalog_gap_stay_unpromoted(self):
        dup = VARIANTS + [dict(VARIANTS[0], id="v-dupe")]
        out = run_rescue_pass([ROW], dup, config=cfg(), now=NOW,
                              gate=lambda r, p: True)
        self.assertEqual((out["promoted"], out["pending"]), (0, 1))
        gap = dict(ROW, sku="EC-2", url="https://www.easycosmetic.de/sauvage",
                   name="Dior Sauvage Eau de Parfum 75 ml")
        out = run_rescue_pass([gap], VARIANTS, config=cfg(), now=NOW,
                              gate=lambda r, p: True)
        self.assertEqual((out["promoted"], out["catalog_gap"]), (0, 1))

    def test_dedupe_and_seen_skip(self):
        out = run_rescue_pass([ROW, dict(ROW)], VARIANTS, config=cfg(), now=NOW)
        self.assertEqual(out["duplicates_skipped"], 1)
        self.assertEqual(out["considered"], 1)
        again = run_rescue_pass([ROW], VARIANTS, config=cfg(), now=NOW,
                                seen_keys=out["seen_keys"])
        self.assertEqual((again["considered"], again["skipped_seen"]), (0, 1))

    def test_cooldown_store_gets_no_promotion(self):
        cooldowns = {"easycosmetic-de": (NOW + timedelta(hours=6)).isoformat()}
        out = run_rescue_pass([ROW], VARIANTS, config=cfg(), now=NOW,
                              cooldowns=cooldowns, gate=lambda r, p: True)
        self.assertEqual((out["promoted"], out["skipped_cooldown"]), (0, 1))

    def test_caps_deadline_and_kill_switch(self):
        rows = [dict(ROW, sku=f"EC-{i}") for i in range(10)]
        out = run_rescue_pass(rows, VARIANTS, config=cfg(max_pending=3), now=NOW)
        self.assertEqual(out["considered"], 3)
        ticks = iter([0.0, 999.0])
        out = run_rescue_pass(rows, VARIANTS, config=cfg(), now=NOW,
                              monotonic=lambda: next(ticks, 999.0))
        self.assertTrue(out["deadline_hit"])
        out = run_rescue_pass(rows, VARIANTS, config=cfg(enabled=False), now=NOW)
        self.assertEqual(out["considered"], 0)

    def test_config_hard_clamped(self):
        config = rescue_config({
            "SCENTHUNTER_RESCUE_MAX_PENDING": "100000",
            "SCENTHUNTER_RESCUE_MAX_SECONDS": "99999",
        })
        self.assertEqual(config["max_pending"], 100)
        self.assertEqual(config["max_seconds"], 120)
        self.assertFalse(rescue_config(
            {"SCENTHUNTER_RESCUE_ENABLED": "0"})["enabled"])


if __name__ == "__main__":
    unittest.main()
