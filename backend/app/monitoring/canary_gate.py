"""Pure, opt-in policy for evaluating a staged catalog cutover.

This module never routes traffic, reads a database, or changes runtime state.
Callers must provide measured metrics and explicitly approved thresholds.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


ROLLOUT_STAGES = ("shadow", "5", "20", "50", "100")
_REQUIRED_LIMITS = (
    "max_error_rate",
    "max_p95_latency_ms",
    "max_parity_mismatch_rate",
    "max_stale_offer_rate",
    "max_oldest_queue_age_seconds",
)
_STAGE_REQUIREMENTS = {
    "shadow": {"minimum_searches": 100, "minimum_observation_minutes": 1440},
    "5": {"minimum_searches": 100, "minimum_observation_minutes": 120},
    "20": {"minimum_searches": 250, "minimum_observation_minutes": 240},
    "50": {"minimum_searches": 500, "minimum_observation_minutes": 480},
    "100": {"minimum_searches": 0, "minimum_observation_minutes": 1440},
}


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def evaluate_rollout_gate(
    observed_stage: str,
    metrics: Mapping[str, Any],
    limits: Mapping[str, Any],
    *,
    operator_approved: bool = False,
) -> dict[str, Any]:
    """Return whether the observed stage is safe to promote one step.

    Thresholds are mandatory caller inputs; no production defaults are supplied.
    The function is intentionally advisory and has no side effects.
    """
    if observed_stage not in ROLLOUT_STAGES:
        raise ValueError(f"observed_stage must be one of {ROLLOUT_STAGES}")
    if not isinstance(metrics, Mapping) or not isinstance(limits, Mapping):
        raise ValueError("metrics and limits must be mappings")

    missing_limits = [key for key in _REQUIRED_LIMITS if key not in limits]
    if missing_limits:
        raise ValueError("missing approved limits: " + ", ".join(missing_limits))

    blockers: list[str] = []
    normalized_limits = {}
    for key in _REQUIRED_LIMITS:
        value = _finite_number(limits[key], key)
        if value < 0:
            raise ValueError(f"{key} must not be negative")
        normalized_limits[key] = value

    metric_names = (
        "error_rate",
        "p95_latency_ms",
        "parity_mismatch_rate",
        "stale_offer_rate",
        "oldest_queue_age_seconds",
        "completed_searches",
        "observation_minutes",
        "critical_alerts",
        "unexpected_quarantines",
    )
    observed = {}
    for key in metric_names:
        if key not in metrics:
            blockers.append(f"missing_metric:{key}")
            continue
        observed[key] = _finite_number(metrics[key], key)
        if observed[key] < 0:
            raise ValueError(f"{key} must not be negative")

    comparisons = (
        ("error_rate", "max_error_rate"),
        ("p95_latency_ms", "max_p95_latency_ms"),
        ("parity_mismatch_rate", "max_parity_mismatch_rate"),
        ("stale_offer_rate", "max_stale_offer_rate"),
        ("oldest_queue_age_seconds", "max_oldest_queue_age_seconds"),
    )
    for metric_name, limit_name in comparisons:
        if metric_name in observed and observed[metric_name] > normalized_limits[limit_name]:
            blockers.append(f"threshold_exceeded:{metric_name}")

    requirements = _STAGE_REQUIREMENTS[observed_stage]
    if observed.get("completed_searches", -1) < requirements["minimum_searches"]:
        blockers.append("insufficient_search_sample")
    if observed.get("observation_minutes", -1) < requirements["minimum_observation_minutes"]:
        blockers.append("insufficient_observation_window")
    if observed.get("critical_alerts", 1) != 0:
        blockers.append("critical_alerts_present")
    if observed.get("unexpected_quarantines", 1) != 0:
        blockers.append("unexpected_connector_quarantine")
    if operator_approved is not True:
        blockers.append("operator_approval_required")

    index = ROLLOUT_STAGES.index(observed_stage)
    next_stage = ROLLOUT_STAGES[index + 1] if index + 1 < len(ROLLOUT_STAGES) else None
    ready = not blockers
    return {
        "observed_stage": observed_stage,
        "next_stage": next_stage,
        "ready_to_promote": ready and next_stage is not None,
        "ready_for_final_acceptance": ready and next_stage is None,
        "blockers": blockers,
        "measured_metrics": observed,
        "approved_limits": normalized_limits,
        "side_effects": False,
    }
