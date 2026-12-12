"""Fase 0 automation: catalog rotation without manual launches.

Replaces hand-launched fill-holes/discovery blocks (the bottleneck proven
11-12 Dec 2026) with a scheduled cycle inside the always-on worker:

- every cycle alternates fill-holes and discovery chunks over the three
  fixed retailers (Sabina, Parfumzentrum, Easycosmetic) only;
- the rotation cursor per mode is persisted in DB (automation_state), so
  a restart resumes instead of retrying the same first targets forever;
- every cycle outcome is written to automation_ledger (promoted/pending
  reasons aggregate), and a retailer that blocks (429/anti-bot) goes into
  cooldown instead of being hammered — never bypassed;
- once a day a diagnosis summary (coverage, pending by reason) is logged
  and stored in the ledger.

Refresh of expiring offers stays in postgres_worker (queue-based, deduped);
price history is already appended on every promotion
(app/offers/persistence.promote_offer) and refresh
(app/pricing/offer_refresh.refresh_offer_observation), so the price-history
differentiator accumulates silently from Fase 0 at zero extra cost.

Kill switch: SCENTHUNTER_AUTOMATION_ENABLED=0.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("scenthunter.automation")

MODES = ("fill-holes", "discovery")
COOLDOWN_HOURS = 6


# ---------------------------------------------------------------- pure logic
def next_cursor(cursor: int, chunk: int, total: int) -> int:
    """Advance the rotation cursor, wrapping at the end of the target list."""
    if total <= 0:
        return 0
    return (max(cursor, 0) + max(chunk, 0)) % total


def chunk_targets(targets: list, cursor: int, chunk: int) -> list:
    """Take `chunk` targets starting at cursor, wrapping around."""
    if not targets or chunk <= 0:
        return []
    start = max(cursor, 0) % len(targets)
    rotated = targets[start:] + targets[:start]
    return rotated[:chunk]


def retailer_in_cooldown(cooldowns: dict, slug: str, now: datetime) -> bool:
    until = cooldowns.get(slug)
    if not until:
        return False
    try:
        return datetime.fromisoformat(str(until).replace("Z", "+00:00")) > now
    except ValueError:
        return False


def filter_cooldown(targets: list, cooldowns: dict, now: datetime) -> list:
    return [t for t in targets if not retailer_in_cooldown(cooldowns, t["store_slug"], now)]


def diagnosis_summary(rows: list, pending: list) -> dict:
    zero = [r for r in rows if sum(r["publishable_by_store"].values()) == 0]
    holes = sum(
        1
        for r in rows
        if sum(r["publishable_by_store"].values()) > 0
        for v in r["publishable_by_store"].values()
        if v == 0
    )
    return {
        "variants": len(rows),
        "with_publishable": len(rows) - len(zero),
        "at_zero": len(zero),
        "hole_cells": holes,
        "pending_by_reason": {f"{slug}:{reason}": n for slug, reason, n in pending},
    }


def env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "").strip() or default))
    except ValueError:
        return default


def automation_enabled() -> bool:
    return os.environ.get("SCENTHUNTER_AUTOMATION_ENABLED", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }


# ---------------------------------------------------------------- DB state
def _load_batch_module():
    """Load scripts/coverage_discovery_batch.py (not a package) by path."""
    path = Path(__file__).resolve().parents[2] / "scripts" / "coverage_discovery_batch.py"
    spec = importlib.util.spec_from_file_location("coverage_discovery_batch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _get_state(session, key: str, default):
    from sqlalchemy import text

    row = session.execute(
        text("SELECT value FROM automation_state WHERE key = :key"), {"key": key}
    ).scalar()
    if row is None:
        return default
    return json.loads(row) if isinstance(row, str) else row


def _set_state(session, key: str, value) -> None:
    from sqlalchemy import text

    session.execute(
        text(
            "INSERT INTO automation_state (key, value, updated_at) "
            "VALUES (:key, CAST(:value AS JSON), now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
        ),
        {"key": key, "value": json.dumps(value)},
    )


def _ledger(session, kind: str, detail: dict) -> None:
    from sqlalchemy import text

    session.execute(
        text(
            "INSERT INTO automation_ledger (kind, detail, created_at) "
            "VALUES (:kind, CAST(:detail AS JSON), now())"
        ),
        {"kind": kind, "detail": json.dumps(detail, default=str)},
    )


# ---------------------------------------------------------------- cycle
def run_automation_cycle(session_factory, *, now: datetime | None = None) -> dict:
    """One rotation chunk. Returns the outcome dict written to the ledger."""
    now = now or datetime.now(timezone.utc)
    batch = _load_batch_module()
    chunk = env_int("SCENTHUNTER_AUTOMATION_CHUNK", 5)
    max_minutes = env_int("SCENTHUNTER_AUTOMATION_MAX_MINUTES", 8)

    with session_factory() as session, session.begin():
        mode_index = _get_state(session, "mode_index", 0)
        mode = MODES[int(mode_index) % len(MODES)]
        cursor = int(_get_state(session, f"cursor:{mode}", 0))
        cooldowns = _get_state(session, "retailer_cooldowns", {}) or {}

    with session_factory() as session:
        rows = batch._variant_rows(session, now)
    if mode == "fill-holes":
        all_targets = [
            {"store_slug": t["store_slug"], "query": t["query"],
             "label": f"hole {t['brand']} {t['fragrance']} cells={len(t['cells'])}"}
            for t in batch.hole_fragrance_targets(rows)
        ]
    else:
        all_targets = [
            {"store_slug": slug, "query": t["query"],
             "label": f"discovery {t['brand']} {t['fragrance']}"}
            for t in batch.zero_fragrance_targets(rows, 10**9)
            for slug in batch.COVERAGE_STORE_SLUGS
        ]
    targets = filter_cooldown(chunk_targets(all_targets, cursor, chunk), cooldowns, now)

    outcomes = batch.run_batch(
        session_factory, targets, apply=True,
        max_candidates=40, max_fetches=60, sleep_seconds=2.0,
        deadline=time.monotonic() + max_minutes * 60,
    )
    outcome = {k: int(v) for k, v in sorted(outcomes.items())}

    # A blocked retailer rests; the cycle never retries it in a loop.
    if outcome.get("blocked"):
        for target in targets:
            cooldowns[target["store_slug"]] = (
                now + timedelta(hours=COOLDOWN_HOURS)
            ).isoformat()

    detail = {
        "mode": mode, "cursor_before": cursor,
        "cursor_after": next_cursor(cursor, chunk, len(all_targets)),
        "targets_total": len(all_targets), "targets_run": len(targets),
        "outcomes": outcome,
    }
    with session_factory() as session, session.begin():
        _set_state(session, f"cursor:{mode}", detail["cursor_after"])
        _set_state(session, "mode_index", int(mode_index) + 1)
        _set_state(session, "retailer_cooldowns", cooldowns)
        _ledger(session, "cycle", detail)
    log.info("AUTOMATION cycle %s", json.dumps(detail))
    return detail


def run_daily_diagnosis(session_factory, *, now: datetime | None = None) -> dict | None:
    """Once per UTC day: coverage + pending-by-reason into log and ledger."""
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    with session_factory() as session, session.begin():
        if _get_state(session, "diagnosis_day", None) == today:
            return None
        _set_state(session, "diagnosis_day", today)
    batch = _load_batch_module()
    with session_factory() as session:
        rows = batch._variant_rows(session, now)
        pending = batch._pending_counts(session)
    summary = diagnosis_summary(rows, pending)
    with session_factory() as session, session.begin():
        _ledger(session, "diagnosis", summary)
    log.info("AUTOMATION diagnosis %s", json.dumps(summary, default=str))
    return summary
