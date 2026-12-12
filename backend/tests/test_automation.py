"""Fase 0 automation pure-logic tests (no DB, no network)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.workers.automation import (  # noqa: E402
    COOLDOWN_HOURS, RSS_SKIP_MB, chunk_targets, diagnosis_summary,
    filter_cooldown, next_cursor, pacing_config, parse_rss_mb,
    retailer_in_cooldown,
)

NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


class CursorTests(unittest.TestCase):
    def test_advances_and_wraps(self):
        self.assertEqual(next_cursor(0, 5, 48), 5)
        self.assertEqual(next_cursor(45, 5, 48), 2)
        self.assertEqual(next_cursor(10, 5, 0), 0)

    def test_chunk_wraps_without_repeating_first_targets(self):
        targets = [{"store_slug": "sabina-es", "n": i} for i in range(7)]
        self.assertEqual([t["n"] for t in chunk_targets(targets, 5, 5)], [5, 6, 0, 1, 2])
        self.assertEqual(chunk_targets([], 0, 5), [])


class CooldownTests(unittest.TestCase):
    def test_blocked_retailer_rests_then_returns(self):
        cooldowns = {"sabina-es": (NOW + timedelta(hours=6)).isoformat()}
        self.assertTrue(retailer_in_cooldown(cooldowns, "sabina-es", NOW))
        self.assertFalse(retailer_in_cooldown(
            cooldowns, "sabina-es", NOW + timedelta(hours=7)))
        targets = [{"store_slug": "sabina-es"}, {"store_slug": "easycosmetic-de"}]
        self.assertEqual(
            [t["store_slug"] for t in filter_cooldown(targets, cooldowns, NOW)],
            ["easycosmetic-de"],
        )


class DiagnosisTests(unittest.TestCase):
    def test_summary_counts(self):
        rows = [
            {"publishable_by_store": {"sabina-es": 1, "parfumzentrum-de": 0,
                                      "easycosmetic-de": 1}},
            {"publishable_by_store": {"sabina-es": 0, "parfumzentrum-de": 0,
                                      "easycosmetic-de": 0}},
        ]
        summary = diagnosis_summary(rows, [("sabina-es", "pending_reason", 3)])
        self.assertEqual(summary["variants"], 2)
        self.assertEqual(summary["with_publishable"], 1)
        self.assertEqual(summary["at_zero"], 1)
        self.assertEqual(summary["hole_cells"], 1)
        self.assertEqual(summary["pending_by_reason"], {"sabina-es:pending_reason": 3})


class PacingTests(unittest.TestCase):
    """Fase 1 acceleration: faster, but politeness bounds never move."""

    def test_defaults_accelerated_but_polite(self):
        config = pacing_config({})
        self.assertEqual(config["chunk"], 8)
        self.assertEqual(config["max_minutes"], 8)
        self.assertEqual(config["max_candidates"], 15)
        self.assertEqual(config["max_fetches"], 60)
        self.assertEqual(config["sleep_seconds"], 2.0)
        self.assertEqual(config["cooldown_hours"], 6)
        self.assertEqual(COOLDOWN_HOURS, 6)

    def test_env_cannot_hammer_retailers(self):
        config = pacing_config({
            "SCENTHUNTER_AUTOMATION_CHUNK": "500",
            "SCENTHUNTER_AUTOMATION_MAX_MINUTES": "999",
            "SCENTHUNTER_AUTOMATION_MAX_CANDIDATES": "400",
            "SCENTHUNTER_AUTOMATION_MAX_FETCHES": "10000",
        })
        self.assertEqual(config["chunk"], 10)
        self.assertEqual(config["max_minutes"], 10)
        self.assertEqual(config["max_candidates"], 20)
        self.assertEqual(config["max_fetches"], 80)
        # Sleep/cooldown have no env knob at all.
        self.assertEqual(config["sleep_seconds"], 2.0)
        self.assertEqual(config["cooldown_hours"], 6)

    def test_env_garbage_and_zero_fall_back_safely(self):
        config = pacing_config({
            "SCENTHUNTER_AUTOMATION_CHUNK": "abc",
            "SCENTHUNTER_AUTOMATION_MAX_FETCHES": "0",
        })
        self.assertEqual(config["chunk"], 8)
        self.assertEqual(config["max_fetches"], 1)

    def test_rss_parse_and_skip_threshold(self):
        self.assertEqual(parse_rss_mb("VmRSS:\t  512000 kB\n"), 500)
        self.assertIsNone(parse_rss_mb("Name:\tpython\n"))
        self.assertGreaterEqual(RSS_SKIP_MB, 800)
        self.assertLess(RSS_SKIP_MB, 1024)


if __name__ == "__main__":
    unittest.main()
