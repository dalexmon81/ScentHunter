import unittest

from app.monitoring.canary_gate import evaluate_rollout_gate


LIMITS = {
    "max_error_rate": 0.01,
    "max_p95_latency_ms": 800,
    "max_parity_mismatch_rate": 0.005,
    "max_stale_offer_rate": 0.02,
    "max_oldest_queue_age_seconds": 1800,
}

METRICS = {
    "error_rate": 0.001,
    "p95_latency_ms": 500,
    "parity_mismatch_rate": 0.001,
    "stale_offer_rate": 0.01,
    "oldest_queue_age_seconds": 60,
    "completed_searches": 100,
    "observation_minutes": 120,
    "critical_alerts": 0,
    "unexpected_quarantines": 0,
}


class CanaryGateTests(unittest.TestCase):
    def test_requires_explicit_operator_approval(self):
        result = evaluate_rollout_gate("5", METRICS, LIMITS)
        self.assertFalse(result["ready_to_promote"])
        self.assertIn("operator_approval_required", result["blockers"])

    def test_approves_promotion_at_exact_threshold_boundaries(self):
        metrics = dict(METRICS)
        metrics.update({
            "error_rate": LIMITS["max_error_rate"],
            "p95_latency_ms": LIMITS["max_p95_latency_ms"],
            "parity_mismatch_rate": LIMITS["max_parity_mismatch_rate"],
            "stale_offer_rate": LIMITS["max_stale_offer_rate"],
            "oldest_queue_age_seconds": LIMITS["max_oldest_queue_age_seconds"],
        })
        result = evaluate_rollout_gate(
            "5", metrics, LIMITS, operator_approved=True,
        )
        self.assertTrue(result["ready_to_promote"])
        self.assertEqual(result["next_stage"], "20")
        self.assertFalse(result["ready_for_final_acceptance"])
        self.assertFalse(result["side_effects"])

    def test_blocks_threshold_regression(self):
        metrics = dict(METRICS, error_rate=0.01001)
        result = evaluate_rollout_gate(
            "5", metrics, LIMITS, operator_approved=True,
        )
        self.assertFalse(result["ready_to_promote"])
        self.assertIn("threshold_exceeded:error_rate", result["blockers"])

    def test_blocks_missing_sample_and_observation_window(self):
        metrics = dict(METRICS, completed_searches=99, observation_minutes=119)
        result = evaluate_rollout_gate(
            "5", metrics, LIMITS, operator_approved=True,
        )
        self.assertIn("insufficient_search_sample", result["blockers"])
        self.assertIn("insufficient_observation_window", result["blockers"])

    def test_blocks_critical_alerts_and_unexpected_quarantine(self):
        metrics = dict(METRICS, critical_alerts=1, unexpected_quarantines=1)
        result = evaluate_rollout_gate(
            "5", metrics, LIMITS, operator_approved=True,
        )
        self.assertIn("critical_alerts_present", result["blockers"])
        self.assertIn("unexpected_connector_quarantine", result["blockers"])

    def test_shadow_requires_full_day_of_observation(self):
        metrics = dict(METRICS, observation_minutes=1439)
        result = evaluate_rollout_gate(
            "shadow", metrics, LIMITS, operator_approved=True,
        )
        self.assertIn("insufficient_observation_window", result["blockers"])

    def test_final_stage_reports_acceptance_not_another_promotion(self):
        metrics = dict(METRICS, observation_minutes=1440, completed_searches=0)
        result = evaluate_rollout_gate(
            "100", metrics, LIMITS, operator_approved=True,
        )
        self.assertTrue(result["ready_for_final_acceptance"])
        self.assertIsNone(result["next_stage"])
        self.assertFalse(result["ready_to_promote"])

    def test_requires_all_approved_limits(self):
        with self.assertRaisesRegex(ValueError, "missing approved limits"):
            evaluate_rollout_gate("5", METRICS, {}, operator_approved=True)

    def test_rejects_non_finite_or_negative_thresholds(self):
        for invalid in (float("nan"), float("inf"), -0.1, True):
            limits = dict(LIMITS, max_error_rate=invalid)
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    evaluate_rollout_gate(
                        "5", METRICS, limits, operator_approved=True,
                    )

    def test_non_boolean_operator_approval_is_rejected(self):
        result = evaluate_rollout_gate(
            "5", METRICS, LIMITS, operator_approved="true",
        )
        self.assertIn("operator_approval_required", result["blockers"])
        self.assertFalse(result["ready_to_promote"])

    def test_missing_metric_is_a_blocker_not_a_pass(self):
        metrics = dict(METRICS)
        del metrics["p95_latency_ms"]
        result = evaluate_rollout_gate(
            "5", metrics, LIMITS, operator_approved=True,
        )
        self.assertIn("missing_metric:p95_latency_ms", result["blockers"])
        self.assertFalse(result["ready_to_promote"])


if __name__ == "__main__":
    unittest.main()
