import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.catalog.coverage_ceiling import (  # noqa: E402
    classify_variant, exit_plan, exit_target, measure_ceiling,
    needed_conversion, sensitivity)

R = ("sabina-es", "parfumzentrum-de", "easycosmetic-de")


def cells(variant, states):
    return [{"variant_id": variant, "retailer": r, "state": s}
            for r, s in zip(R, states)]


class CeilingTests(unittest.TestCase):
    def test_exit_target_548(self):
        self.assertEqual(exit_target(548), 329)
        self.assertEqual(exit_target(0), 0)

    def test_classify(self):
        self.assertEqual(classify_variant(["stale_offer"]), "covered")
        self.assertEqual(classify_variant(["pending_match"]), "likely")
        self.assertEqual(classify_variant(
            ["searched_not_found"] * 3), "proven_absent")
        self.assertEqual(classify_variant(
            ["searched_not_found", "not_searched"]), "unknown")

    def test_bounds_and_fresh(self):
        data = (cells("a", ["fresh_offer", "not_searched", "not_searched"])
                + cells("b", ["pending_match"] * 3)
                + cells("c", ["searched_not_found"] * 3))
        m = measure_ceiling(data, total_variants=4)
        self.assertEqual((m["fresh_covered"], m["lower_bound"],
                          m["likely_ceiling"], m["upper_bound"]), (1, 1, 2, 3))
        self.assertEqual(m["unknown"], 1)  # variante mai vista
        self.assertEqual(m["verdict"], "unknown")

    def test_impossible_with_3(self):
        data = []
        for i in range(300):
            data += cells(f"v{i}", ["searched_not_found"] * 3)
        m = measure_ceiling(data, total_variants=548)
        self.assertEqual(m["upper_bound"], 248)
        self.assertEqual(m["verdict"], "impossible_with_3_retailers")

    def test_feasible_likely(self):
        data = []
        for i in range(330):
            data += cells(f"v{i}", ["pending_match", "not_searched",
                                    "not_searched"])
        m = measure_ceiling(data, total_variants=548)
        self.assertEqual(m["verdict"], "feasible_likely")

    def test_strongest_state_wins_and_allowlist(self):
        data = cells("a", ["searched_not_found"] * 3) + [
            {"variant_id": "a", "retailer": "sabina-es",
             "state": "fresh_offer"},
            {"variant_id": "a", "retailer": "deloox-de",
             "state": "fresh_offer"},
            {"variant_id": "a", "retailer": "sabina-es", "state": "bogus"}]
        m = measure_ceiling(data, total_variants=1)
        self.assertEqual(m["fresh_covered"], 1)
        self.assertEqual((m["ignored_cells"], m["invalid_cells"]), (1, 1))

    def test_needed_conversion(self):
        m = {"gap_to_target": 275, "likely_only": 100, "unknown": 350}
        n = needed_conversion(m)
        self.assertEqual(n["pct_of_likely_needed"], 100.0)
        self.assertEqual(n["pct_of_unknown_needed_after_likely"], 50.0)
        self.assertTrue(n["reachable_even_converting_all_likely_and_unknown"])

    def test_exit_plan_scenarios_are_assumptions(self):
        m = {"gap_to_target": 275, "verdict": "unknown"}
        p = exit_plan(m, targets_per_day=600, hit_rates=(0.10,))
        self.assertEqual(p["scenarios"][0]["days_to_target"], 5)
        p0 = exit_plan(m, targets_per_day=600, hit_rates=(0.0,))
        self.assertIsNone(p0["scenarios"][0]["days_to_target"])

    def test_sensitivity_real_numbers(self):
        rows = {r["assumed_ceiling"]: r for r in sensitivity()}
        self.assertFalse(rows[300]["feasible"])
        self.assertTrue(rows[400]["feasible"])
        self.assertEqual(rows[400]["new_covered_needed"], 275)
        self.assertEqual(rows[329]["pct_of_ceiling_to_capture"], 100.0)


if __name__ == "__main__":
    unittest.main()
