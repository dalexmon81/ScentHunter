"""Fase 0 automation pure-logic tests (no DB, no network)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.workers.automation import (  # noqa: E402
    chunk_targets, diagnosis_summary, filter_cooldown, next_cursor,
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


if __name__ == "__main__":
    unittest.main()
