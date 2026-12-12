"""Fase 1: rescue matching pass inside the automation worker.

Why: coverage 54/548 (12 Dec 2026), pending ~1,096 of which ~85%
(no_exact + incomplete facts) are correctable from explicit facts already
fetched. Re-fetching them wastes the fetch budget; this pass reprocesses
stored pending facts with zero extra retailer requests.

Safety contract (never relaxed here):
- propose-only: fase1_next_matching.propose_match returns a proposal;
  promotion happens ONLY through the injected canonical-matching gate
  callback. No gate injected = dry-run counting, nothing promoted.
- unique explicit identity only (brand/concentration/size); ambiguous,
  conflict, catalog-gap stay pending / catalog-review queue. No variant
  is ever auto-created, no price/offer invented.
- bounded: max_pending hard-clamped, deadline respected, dedupe by
  store+SKU/URL, already-seen keys skipped (persisted by caller) so the
  same pending is not retried every 15-minute cycle forever.
- a retailer in block cooldown gets no promotions this cycle (its data
  is already stored, but we do not act on a blocked retailer at all).
- gate exceptions are counted, never crash the automation cycle.
"""
from __future__ import annotations

import os
import time
from collections import Counter
from datetime import datetime

from app.catalog.fase1_next_matching import pending_key, propose_match, triage_pending

RESCUE_DEFAULTS = {"max_pending": 50, "max_seconds": 60}
RESCUE_LIMITS = {"max_pending": (1, 100), "max_seconds": (5, 120)}
SEEN_KEEP = 500  # bounded idempotency memory persisted in automation_state


def rescue_enabled(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("SCENTHUNTER_RESCUE_ENABLED", "1")).strip().lower() in {
        "1", "true", "yes", "on",
    }


def rescue_config(env: dict | None = None) -> dict:
    """Clamped rescue pacing; a typo cannot unbound the pass."""
    env = os.environ if env is None else env
    config = {"enabled": rescue_enabled(env)}
    for key, default in RESCUE_DEFAULTS.items():
        raw = str(env.get(f"SCENTHUNTER_RESCUE_{key.upper()}", "")).strip()
        try:
            value = int(raw) if raw else default
        except ValueError:
            value = default
        low, high = RESCUE_LIMITS[key]
        config[key] = min(high, max(low, value))
    return config


def _priority_rows(rows: list[dict]) -> list[dict]:
    """Deduped pending, hole/zero-variant first (triage_pending order)."""
    triage = triage_pending(rows)
    by_key: dict[str, dict] = {}
    for row in rows:
        by_key.setdefault(pending_key(row), row)
    ordered = [by_key[k] for k in triage["priority_keys"] if k in by_key]
    seen = {pending_key(r) for r in ordered}
    ordered += [r for k, r in by_key.items() if k not in seen]
    return ordered


def run_rescue_pass(
    pending_rows: list[dict],
    variants: list[dict],
    *,
    gate=None,
    cooldowns: dict | None = None,
    seen_keys: list | None = None,
    config: dict | None = None,
    now: datetime | None = None,
    monotonic=time.monotonic,
) -> dict:
    """One bounded rescue pass. Returns ledger-ready summary + seen keys.

    gate(row, proposal) -> bool is the ONLY promotion path
    (canonical_matching in production). gate=None means dry-run.
    """
    config = config or rescue_config()
    summary = {
        "enabled": bool(config.get("enabled", True)),
        "dry_run": gate is None,
        "considered": 0, "proposed": 0, "promoted": 0,
        "gate_rejected": 0, "gate_errors": 0,
        "pending": 0, "catalog_gap": 0,
        "skipped_seen": 0, "skipped_cooldown": 0,
        "duplicates_skipped": 0, "deadline_hit": False,
        "by_reason": {}, "by_store": {},
    }
    seen = list(seen_keys or [])
    if not summary["enabled"]:
        summary["seen_keys"] = seen[-SEEN_KEEP:]
        return summary

    from app.workers.automation import retailer_in_cooldown

    cooldowns = cooldowns or {}
    now = now or datetime.now().astimezone()
    deadline = monotonic() + config["max_seconds"]
    rows = _priority_rows(list(pending_rows or []))
    summary["duplicates_skipped"] = max(
        0, len(pending_rows or []) - len(rows))
    seen_set = set(seen)
    reasons: Counter = Counter()
    stores: Counter = Counter()

    for row in rows:
        if summary["considered"] >= config["max_pending"]:
            break
        if monotonic() >= deadline:
            summary["deadline_hit"] = True
            break
        key = pending_key(row)
        if key in seen_set:
            summary["skipped_seen"] += 1
            continue
        summary["considered"] += 1
        seen.append(key)
        seen_set.add(key)
        store = row.get("store") or row.get("store_slug") or "?"
        stores[store] += 1
        proposal = propose_match(row, variants)
        reasons[proposal.get("reason") or proposal["status"]] += 1
        if proposal["status"] == "catalog_gap":
            summary["catalog_gap"] += 1
            continue
        if proposal["status"] != "propose":
            summary["pending"] += 1
            continue
        summary["proposed"] += 1
        if retailer_in_cooldown(cooldowns, store, now):
            summary["skipped_cooldown"] += 1
            continue
        if gate is None:
            continue  # dry-run: counted, never promoted
        try:
            if gate(row, proposal):
                summary["promoted"] += 1
            else:
                summary["gate_rejected"] += 1
        except Exception:  # gate failure must not kill the cycle
            summary["gate_errors"] += 1

    summary["by_reason"] = dict(reasons.most_common())
    summary["by_store"] = dict(stores.most_common())
    summary["seen_keys"] = seen[-SEEN_KEEP:]
    return summary
