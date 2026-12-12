import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.monitor.daily_report import (  # noqa: E402
    build_daily_report, offer_freshness, render_markdown,
    should_run_daily, thresholds_config,
)

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def offer(store="parfumzentrum-de", title="Hawas Kobra 100 ml", hours=1,
          **kw):
    base = {"store": store, "title": title, "active": True,
            "publishable": True, "availability": "in_stock",
            "captured_at": (NOW - timedelta(hours=hours)).isoformat()}
    base.update(kw)
    return base


def sample(**overrides):
    data = {
        "variants": [
            {"id": 1, "publishable_by_store": {"sabina-es": 1, "parfumzentrum-de": 1}},
            {"id": 2, "publishable_by_store": {"sabina-es": 0, "parfumzentrum-de": 1}},
            {"id": 3, "publishable_by_store": {"sabina-es": 0, "parfumzentrum-de": 0}},
            {"id": 4, "publishable_by_store": {"sabina-es": 0, "parfumzentrum-de": 0}},
        ],
        "offers": [offer(), offer(title="Liquid Brun 100 ml", hours=2),
                   offer(store="sabina-es", title="Altro 50 ml", hours=3,
                         availability="out_of_stock")],
        "pending": [{"reason": "no_candidates", "store": "sabina-es"}],
        "automation": {"last_cycle_at": (NOW - timedelta(minutes=10)).isoformat(),
                       "cycles_24h": 90, "promoted_24h": 12, "cooldowns": {}},
        "previous": {"metrics": {
            "coverage": {"with_publishable": 1, "at_zero": 3, "hole_cells": 1,
                         "coverage_pct": 25.0},
            "freshness": {"fresh_pct": 100.0, "active_offers": 2}}},
    }
    data.update(overrides)
    return data


class DailyMonitorTest(unittest.TestCase):
    def test_coverage_and_deltas(self):
        report = build_daily_report(sample(), now=NOW)
        cov = report["metrics"]["coverage"]
        self.assertEqual((cov["variants"], cov["with_publishable"],
                          cov["at_zero"], cov["hole_cells"]), (4, 2, 2, 1))
        self.assertEqual(cov["coverage_pct"], 50.0)
        self.assertEqual(report["deltas_vs_previous"]["with_publishable"], 1)
        self.assertIn("coverage=2/4", report["summary_line"])

    def test_freshness_gates_and_expiring(self):
        self.assertEqual(offer_freshness(offer(hours=1), NOW), "fresh")
        self.assertEqual(offer_freshness(offer(hours=21), NOW), "expiring")
        self.assertEqual(offer_freshness(offer(hours=25), NOW), "stale")
        self.assertEqual(offer_freshness(offer(captured_at=None), NOW), "unknown")
        # API.SH: gate 12h su provider_fetched_at, captured_at irrilevante
        api = offer(hours=1, source="notino-api.sh",
                    provider_fetched_at=(NOW - timedelta(hours=13)).isoformat())
        self.assertEqual(offer_freshness(api, NOW), "stale")

    def test_out_of_stock_fresh_still_counts(self):
        report = build_daily_report(sample(), now=NOW)
        self.assertEqual(report["metrics"]["freshness"]["fresh_pct"], 100.0)
        self.assertEqual(report["status"], "ok")  # copertura 50% = solo info

    def test_alerts_stale_watchlist_and_silence(self):
        data = sample(
            offers=[offer(hours=30)],  # Hawas stale, Liquid Brun assente
            automation={"last_cycle_at": (NOW - timedelta(hours=3)).isoformat(),
                        "cooldowns": {"sabina-es": (NOW + timedelta(hours=2)).isoformat()}})
        report = build_daily_report(data, now=NOW)
        codes = {a["code"] for a in report["alerts"]}
        self.assertEqual(report["status"], "critical")
        self.assertTrue({"freshness_below_target", "stale_offers",
                         "watchlist_missing", "automation_silent",
                         "retailer_cooldown"} <= codes)

    def test_coverage_drop_alert(self):
        data = sample(previous={"metrics": {"coverage": {
            "with_publishable": 4, "at_zero": 0, "hole_cells": 0,
            "coverage_pct": 100.0}, "freshness": {}}})
        codes = {a["code"] for a in build_daily_report(data, now=NOW)["alerts"]}
        self.assertIn("coverage_drop", codes)

    def test_missing_data_never_invented(self):
        report = build_daily_report({}, now=NOW)
        self.assertIsNone(report["metrics"]["coverage"]["variants"])
        self.assertIsNone(report["metrics"]["freshness"]["fresh_pct"])
        self.assertEqual(report["status"], "critical")
        self.assertIn("n/d", render_markdown(report))

    def test_coverage_summary_input(self):
        data = sample(variants=None, coverage={
            "variants": 548, "with_publishable": 54, "at_zero": 494,
            "hole_cells": 78})
        cov = build_daily_report(data, now=NOW)["metrics"]["coverage"]
        self.assertEqual((cov["with_publishable"], cov["coverage_pct"]), (54, 9.9))

    def test_thresholds_clamped_and_idempotent_day(self):
        cfg = thresholds_config({"min_fresh_pct": 0, "max_automation_silence_min": 1})
        self.assertEqual(cfg["min_fresh_pct"], 50.0)
        self.assertEqual(cfg["max_automation_silence_min"], 15.0)
        self.assertTrue(should_run_daily("2026-12-11", NOW))
        self.assertFalse(should_run_daily("2026-12-12", NOW))

    def test_markdown_report(self):
        text = render_markdown(build_daily_report(sample(), now=NOW))
        self.assertIn("Copertura: **2/4**", text)
        self.assertIn("Hawas Kobra OK", text)
        self.assertIn("MONITOR 2026-12-12", text)


if __name__ == "__main__":
    unittest.main()
