"""Refresh-first tests: expiry order, safe caps, no mass cooldown."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.workers.refresh_first import (  # noqa: E402
    allocate_budget, apply_cooldowns, blocked_stores_from_outcomes,
    diagnose_stall, plan_refresh, refresh_config, throughput_report,
)

NOW = datetime(2026, 12, 12, 21, 0, tzinfo=timezone.utc)


def offer(slug, n, age_h, status="active"):
    return {"store_slug": slug, "url": f"https://x/{slug}/{n}",
            "captured_at": NOW - timedelta(hours=age_h), "status": status}


class PlanRefreshTest(unittest.TestCase):
    def test_urgent_before_due_before_expired_earliest_expiry_first(self):
        offers = [offer("sabina-es", 1, 30),          # expired
                  offer("sabina-es", 2, 19),        # due
                  offer("easycosmetic-de", 3, 23),    # urgent, expires sooner
                  offer("easycosmetic-de", 4, 21)]    # urgent
        cfg = dict(refresh_config(), due_age_hours=18)
        plan = plan_refresh(offers, now=NOW, config=cfg)
        self.assertEqual([r["bucket"] for r in plan["selected"]],
                         ["urgent", "urgent", "due", "expired"])
        self.assertTrue(plan["selected"][0]["url"].endswith("/3"))

    def test_recently_attempted_sole_offer_due_under_one_hour_is_retried(self):
        row = offer("sabina-es", 9, 23)
        row["sole_offer"] = True
        row["last_attempt_at"] = (NOW - timedelta(minutes=5)).isoformat()
        plan = plan_refresh([row], now=NOW)
        self.assertEqual(len(plan["selected"]), 1)
        self.assertEqual(plan["selected"][0]["bucket"], "urgent")
        self.assertEqual(plan["counts"].get("attempt_backoff", 0), 0)

    def test_recently_attempted_non_sole_offer_is_backed_off(self):
        row = offer("sabina-es", 10, 23)
        row["last_attempt_at"] = (NOW - timedelta(minutes=5)).isoformat()
        plan = plan_refresh([row], now=NOW)
        self.assertEqual(plan["selected"], [])
        self.assertEqual(plan["counts"]["attempt_backoff"], 1)

    def test_not_due_invalid_inactive_duplicate_counted_not_selected(self):
        offers = [offer("sabina-es", 1, 5), offer("sabina-es", 2, 23, "inactive"),
                  offer("sabina-es", 3, 23), offer("sabina-es", 3, 23),
                  {"store_slug": "sabina-es", "url": "https://x/bad"}]
        plan = plan_refresh(offers, now=NOW)
        self.assertEqual(len(plan["selected"]), 1)
        self.assertEqual(plan["counts"]["not_due"], 1)
        self.assertEqual(plan["counts"]["inactive"], 1)
        self.assertEqual(plan["counts"]["duplicate"], 1)
        self.assertEqual(plan["counts"]["invalid"], 1)

    def test_per_retailer_cap_and_round_robin_fairness(self):
        offers = ([offer("sabina-es", i, 23) for i in range(30)]
                  + [offer("easycosmetic-de", i, 23) for i in range(5)])
        plan = plan_refresh(offers, now=NOW)
        self.assertEqual(plan["per_retailer"]["sabina-es"], 16)  # cap
        self.assertEqual(plan["per_retailer"]["easycosmetic-de"], 5)
        # Round-robin: Easycosmetic not starved behind Sabina backlog.
        first10 = [r["store_slug"] for r in plan["selected"][:10]]
        self.assertIn("easycosmetic-de", first10)
        self.assertEqual(plan["urgent_deferred"], 14)

    def test_cooldown_store_skipped_others_renewed(self):
        cooldowns = {"sabina-es": (NOW + timedelta(hours=6)).isoformat()}
        plan = plan_refresh([offer("sabina-es", 1, 23),
                             offer("easycosmetic-de", 2, 23)],
                            now=NOW, cooldowns=cooldowns)
        self.assertEqual([r["store_slug"] for r in plan["selected"]],
                         ["easycosmetic-de"])
        self.assertEqual(plan["counts"]["cooldown_urgent"], 1)

    def test_config_hard_clamped(self):
        cfg = refresh_config({"SCENTHUNTER_REFRESH_MAX_PER_CYCLE": "9999",
                              "SCENTHUNTER_REFRESH_MAX_PER_RETAILER": "9999",
                              "SCENTHUNTER_REFRESH_DUE_AGE_HOURS": "1"})
        self.assertEqual(cfg["max_per_cycle"], 60)
        self.assertEqual(cfg["max_per_retailer"], 24)
        self.assertEqual(cfg["due_age_hours"], 12)
        self.assertEqual(cfg["sleep_seconds"], 2.0)


class BudgetAndCooldownTest(unittest.TestCase):
    def test_discovery_paused_while_urgent_undrained(self):
        plan = {"selected": [{}] * 40, "urgent_deferred": 3}
        alloc = allocate_budget(60, plan)
        self.assertEqual(alloc["discovery_budget"], 0)
        self.assertTrue(alloc["discovery_paused"])

    def test_discovery_gets_only_leftover(self):
        alloc = allocate_budget(60, {"selected": [{}] * 25,
                                     "urgent_deferred": 0})
        self.assertEqual(alloc["refresh_budget"], 25)
        self.assertEqual(alloc["discovery_budget"], 35)

    def test_only_blocked_store_cools_down(self):
        slugs, unknown = blocked_stores_from_outcomes(
            {"blocked": 1, "blocked:sabina-es": 1, "fetch_promoted": 4})
        self.assertEqual(slugs, ["sabina-es"])
        self.assertFalse(unknown)
        cooled = apply_cooldowns({}, slugs, NOW)
        self.assertEqual(list(cooled), ["sabina-es"])  # not all three

    def test_legacy_bare_blocked_cools_nobody(self):
        slugs, unknown = blocked_stores_from_outcomes({"blocked": 2})
        self.assertEqual(slugs, [])
        self.assertTrue(unknown)
        self.assertEqual(apply_cooldowns({}, slugs, NOW), {})


class ThroughputAndStallTest(unittest.TestCase):
    def test_118_offers_need_about_6_renewals_per_hour(self):
        report = throughput_report(118)
        self.assertEqual(report["required_renewals_per_hour"], 5.9)
        self.assertEqual(report["verdict"], "sustainable")
        self.assertGreater(report["max_sustainable_offers"], 118)

    def test_deficit_is_named_with_numbers(self):
        report = throughput_report(2000, success_rate=0.5)
        self.assertEqual(report["verdict"], "deficit")
        self.assertLess(report["max_sustainable_offers"], 2000)

    def test_stall_diagnosis_names_frozen_retailers(self):
        diag = diagnose_stall(
            {"easycosmetic-de": NOW - timedelta(hours=3),
             "sabina-es": NOW - timedelta(hours=3),
             "parfumzentrum-de": NOW - timedelta(minutes=10)},
            now=NOW,
            cooldowns={"sabina-es": (NOW + timedelta(hours=3)).isoformat(),
                       "easycosmetic-de": (NOW + timedelta(hours=3)).isoformat()},
            last_cycle_at=NOW - timedelta(minutes=20))
        self.assertIn("easycosmetic-de", diag["stale_minutes_by_store"])
        self.assertNotIn("parfumzentrum-de", diag["stale_minutes_by_store"])
        self.assertTrue(any(f.startswith("multi_store_cooldown")
                            for f in diag["flags"]))


if __name__ == "__main__":
    unittest.main()
