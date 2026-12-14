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

Refresh-first (2026-12-12 evening, published 118 -> 79): renewals of
expiring offers run BEFORE discovery every cycle, expiry-ordered under
per-retailer caps (app.workers.refresh_first); discovery gets only the
leftover fetch budget and pauses while urgent renewals are undrained.
Cooldown applies ONLY to stores that actually blocked (per-store
"blocked:<slug>" outcomes) — previously one block cooled down every
target's store for 6h. Cooldown filtering happens before chunking.
Kill switch: SCENTHUNTER_REFRESH_FIRST_ENABLED=0.

Fase 1 rescue pass (2026-12-12): after each batch, stored pending facts
are reprocessed by app.workers.rescue_pass (zero extra retailer fetches,
propose-only; promotion only via the batch module's canonical-matching
gate hook when present, otherwise dry-run counting in the ledger).
Kill switch: SCENTHUNTER_RESCUE_ENABLED=0.

Shopify daily per retailer (Piano B, 13 Dec 2026): Orioudh (1172
proposals dry-run, Liquid Brun 31.85 EUR) and Perfumemarket (only
product_type=Perfume, GTIN-first; wired 13 Dec after activation alone
produced 0 offers because no worker ran it). Once per day (>=20h)
each full products.json catalog is collected and proposals are
promoted ONLY through app.workers.shopify_promote.make_promote
(fail-closed canonical gate; store must be active). Opt-in:
SCENTHUNTER_SHOPIFY_ENABLED=1, plus SCENTHUNTER_PERFUMEMARKET_ENABLED=1
for Perfumemarket; default off even after merge. Never raises into
the cycle; ledger under "shopify" per retailer. 403/429/5xx = stop
+ 6h cooldown, never bypass. Shipping unverified = total null.

Fase 1 acceleration (2026-12-12, coverage 47/548): cycle sleep 30->15 min
and chunk 5->8 targets, but per-target candidates 40->15 so one target
cannot eat the whole fetch budget; fetch cap (60), 2s between fetches and
the 6h blocked-retailer cooldown are unchanged. Still one sequential
thread: peak memory is unchanged, only the duty cycle rises. All pacing
env values are hard-clamped in pacing_config() so a typo cannot hammer
retailers or the 1GB machine.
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


# Fase 1 pacing defaults + hard clamps. The clamps are the safety contract:
# no env value can raise retailer load or cycle length past these bounds.
PACING_DEFAULTS = {
    "chunk": 8,            # targets per cycle (was 5)
    "max_minutes": 8,      # cycle deadline (unchanged)
    "max_candidates": 15,  # candidate URLs per target (was 40: breadth > depth)
    "max_fetches": 60,     # product fetches per cycle (unchanged)
}
PACING_LIMITS = {  # (min, max)
    "chunk": (1, 10),
    "max_minutes": (1, 10),
    "max_candidates": (1, 20),
    "max_fetches": (1, 80),
}
SLEEP_SECONDS = 2.0  # between fetches, never lowered by env
RSS_SKIP_MB = 850    # worker alone near the 1GB machine limit: skip cycle


def pacing_config(env: dict | None = None) -> dict:
    """Clamped pacing from env (defaults: Fase 1 accelerated, still polite)."""
    env = os.environ if env is None else env
    config = {}
    for key, default in PACING_DEFAULTS.items():
        raw = str(env.get(f"SCENTHUNTER_AUTOMATION_{key.upper()}", "")).strip()
        try:
            value = int(raw) if raw else default
        except ValueError:
            value = default
        low, high = PACING_LIMITS[key]
        config[key] = min(high, max(low, value))
    config["sleep_seconds"] = SLEEP_SECONDS
    config["cooldown_hours"] = COOLDOWN_HOURS
    return config


def parse_rss_mb(status_text: str) -> int | None:
    """VmRSS from /proc/self/status text, in MB (None if absent)."""
    for line in status_text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return None


def worker_rss_mb() -> int | None:
    try:
        return parse_rss_mb(Path("/proc/self/status").read_text())
    except OSError:
        return None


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
    # automation_state.value is a SQLAlchemy JSON column. PostgreSQL's
    # driver has already decoded it: a Python str is a legitimate JSON
    # string scalar, not serialized JSON to decode a second time.
    # json.loads("truefalse") caused the production worker crash.
    return default if row is None else row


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


def _run_rescue(session_factory, batch, cooldowns, now) -> dict:
    """Bounded rescue pass; never raises into the automation cycle.

    Production hooks expected on coverage_discovery_batch (added with the
    DB pending export): _pending_rows(session) -> retailer fact dicts,
    _catalog_variants(session) -> variant dicts, and optionally
    canonical_matching_gate(session_factory, row, proposal) -> bool.
    Missing hooks = honest skip in the ledger, not a crash and not a
    silent pretend-success.
    """
    try:
        from app.workers.rescue_pass import rescue_config, run_rescue_pass

        config = rescue_config()
        if not config["enabled"]:
            return {"enabled": False}
        if not (hasattr(batch, "_pending_rows")
                and hasattr(batch, "_catalog_variants")):
            return {"enabled": True, "skipped": "pending_hooks_missing"}
        with session_factory() as session:
            pending_rows = batch._pending_rows(session)
            variants = batch._catalog_variants(session)
        with session_factory() as session, session.begin():
            seen = _get_state(session, "rescue_seen_keys", []) or []
        gate = None
        if hasattr(batch, "canonical_matching_gate"):
            gate = lambda row, proposal: batch.canonical_matching_gate(
                session_factory, row, proposal)
        summary = run_rescue_pass(
            pending_rows, variants, gate=gate, cooldowns=cooldowns,
            seen_keys=seen, config=config, now=now)
        with session_factory() as session, session.begin():
            _set_state(session, "rescue_seen_keys", summary.pop("seen_keys", []))
        return summary
    except Exception as exc:  # rescue must never break coverage rotation
        log.exception("AUTOMATION rescue pass failed")
        return {"enabled": True, "error": type(exc).__name__}


def _run_refresh_first(session_factory, batch, cooldowns, now, pacing, attempts=None):
    """Renew expiring offers before discovery; never raises into cycle.

    Hooks expected on coverage_discovery_batch:
    _expiring_offers(session, now) -> offer dicts (store_slug, store_id,
    url/external_product_id, captured_at, status) and
    _refresh_offer(session_factory, row) -> status str ("promoted",
    "blocked", ...). Missing hooks = honest ledger skip, not pretend
    renewal. Returns (summary, allocation, blocked_slugs).
    """
    try:
        from app.workers.refresh_first import (
            allocate_budget, plan_refresh, refresh_config)

        config = refresh_config()
        if not config["enabled"]:
            return {"enabled": False}, None, []
        if not (hasattr(batch, "_expiring_offers")
                and hasattr(batch, "_refresh_offer")):
            return {"enabled": True, "skipped": "refresh_hooks_missing"}, None, []
        with session_factory() as session:
            offers = batch._expiring_offers(session, now)
        attempts = attempts if attempts is not None else {}
        for offer in offers:  # per-URL backoff input for the planner
            key = f"{offer.get('store_slug')}|{offer.get('url') or offer.get('external_product_id')}"
            if key in attempts:
                offer["last_attempt_at"] = attempts[key]
        plan = plan_refresh(offers, now=now, cooldowns=cooldowns, config=config)
        allocation = allocate_budget(pacing["max_fetches"], plan)
        outcomes: dict[str, int] = {}
        blocked: list[str] = []
        deadline = time.monotonic() + pacing["max_minutes"] * 60 / 2
        for row in plan["selected"][:allocation["refresh_budget"]]:
            if row["store_slug"] in blocked:
                # 13 Dec fix: never keep fetching a retailer that just
                # blocked in this cycle (hammering prolongs the block
                # and burns the deadline). It rests 6h, never bypassed.
                outcomes["skipped_blocked_store"] = outcomes.get(
                    "skipped_blocked_store", 0) + 1
                continue
            if time.monotonic() >= deadline:
                outcomes["deferred_time_limit"] = outcomes.get(
                    "deferred_time_limit", 0) + 1
                continue
            try:
                status = str(batch._refresh_offer(session_factory, row))
            except Exception as exc:  # one bad offer never kills renewal
                log.exception("AUTOMATION refresh failed store=%s",
                              row["store_slug"])
                status = f"error:{type(exc).__name__}"
            outcomes[status] = outcomes.get(status, 0) + 1
            attempts[f"{row['store_slug']}|{row.get('url') or row.get('external_product_id')}"] = now.isoformat()
            if status == "blocked" and row["store_slug"] not in blocked:
                blocked.append(row["store_slug"])
            time.sleep(config["sleep_seconds"])
        cutoff = (now - timedelta(hours=2)).isoformat()
        for key in [k for k, v in attempts.items() if str(v) < cutoff]:
            del attempts[key]
        summary = {"enabled": True, "counts": plan["counts"],
                   "deferred": plan["deferred"],
                   "per_retailer": plan["per_retailer"],
                   "outcomes": outcomes, "allocation": allocation}
        return summary, allocation, blocked
    except Exception as exc:
        log.exception("AUTOMATION refresh-first failed")
        return {"enabled": True, "error": type(exc).__name__}, None, []


# ------------------------------------------------- shopify daily hook
SHOPIFY_CHECKED_AT = datetime(2026, 12, 13, tzinfo=timezone.utc)
# robots/termini ricontrollati e datati 13 Dec 2026 (nessun divieto su
# /products.json); evidenza valuta EUR da pagina prodotto JSON-LD,
# campione Fig Cream 38,90 EUR = products.json. Scadenze nei gate:
# robots/termini 90 giorni, valuta 30 giorni -> poi skipped onesto.
SHOPIFY_CURRENCY_SOURCE = "https://orioudh.com/"
# Perfumemarket evidenza datata 13 Dec 2026 (config example + doc
# scenthunter-perfumemarket-live.md): Liquid Brun 30,99 EUR InStock,
# UPC 6290360375694 == sku JSON (SKU=GTIN provato sul campione).
PERFUMEMARKET_EVIDENCE_URL = (
    "https://perfumemarket.eu/products/"
    "french-avenue-liquid-brun-100ml-edp-men")


def _shopify_fetch_page(host):
    """fetch_page(page): 1 GET products.json, UA identificabile."""
    def fetch_page(page: int):
        import urllib.error
        import urllib.request

        url = f"https://{host}/products.json?limit=250&page={int(page)}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "ScentHunter/1.0 (+https://scenthunter.fly.dev; "
                          "price-comparison)",
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(
                    resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, None
        except Exception:
            return 0, None
    return fetch_page


def _perfumemarket_collect(fetch_page, retailer, *, captured_at,
                           currency_evidence, max_pages, delay_s,
                           sleep, now):
    """Adapter: connettore Perfumemarket (Perfume esatto, GTIN-first)
    con la firma collect di shopify_daily. currency_evidence Orioudh
    ignorata: qui vale StoreEvidence datata Perfumemarket."""
    from app.connectors.perfumemarket_shopify import (
        StoreEvidence, collect_catalog)

    evidence = StoreEvidence(
        currency="EUR",
        currency_source_url=PERFUMEMARKET_EVIDENCE_URL,
        sample_price_match=True, sku_is_gtin_sample=True,
        gtin_source_url=PERFUMEMARKET_EVIDENCE_URL,
        checked_at=SHOPIFY_CHECKED_AT)
    return collect_catalog(
        fetch_page, captured_at=captured_at, evidence=evidence,
        max_pages=max_pages, delay_s=delay_s, sleep=sleep, now=now)


# retailer -> (host, state key, env opt-in aggiuntivo o None, collect)
SHOPIFY_RETAILERS = {
    "orioudh": ("orioudh.com", "shopify_orioudh_state", None, None),
    "perfumemarket": ("perfumemarket.eu", "shopify_perfumemarket_state",
                      "SCENTHUNTER_PERFUMEMARKET_ENABLED",
                      _perfumemarket_collect),
}


def _run_shopify_retailer(session_factory, now, retailer) -> dict:
    from app.connectors.shopify_orioudh_live import CurrencyEvidence
    from app.workers.shopify_daily import run_shopify_daily
    from app.workers.shopify_promote import make_promote

    host, state_key, env_opt_in, collect = SHOPIFY_RETAILERS[retailer]
    if env_opt_in and str(os.environ.get(env_opt_in, "0")).strip() != "1":
        return {"retailer": retailer, "skipped": "retailer_not_enabled"}
    promotion_reasons = {}
    with session_factory() as session, session.begin():
        raw_state = _get_state(session, state_key, {}) or {}
    state = {}
    for key in ("last_fetch_at", "cooldown_until"):
        value = raw_state.get(key)
        state[key] = (datetime.fromisoformat(
            str(value).replace("Z", "+00:00")) if value else None)
    ledger = run_shopify_daily(
        retailer=retailer, enabled=True, state=state,
        fetch_page=_shopify_fetch_page(host),
        currency_evidence=CurrencyEvidence(
            retailer=retailer, currency="EUR",
            source_url=(SHOPIFY_CURRENCY_SOURCE
                        if retailer == "orioudh"
                        else PERFUMEMARKET_EVIDENCE_URL),
            checked_at=SHOPIFY_CHECKED_AT, sample_price_match=True),
        robots_checked_at=SHOPIFY_CHECKED_AT,
        terms_checked_at=SHOPIFY_CHECKED_AT,
        promote=make_promote(
            session_factory, now=now, reasons=promotion_reasons,
            retailer=retailer, host=host,
            source=f"{retailer}_shopify_products"),
        now=now, sleep=time.sleep, collect=collect)
    # Expose exact fail-closed gate reasons in the automation ledger.
    ledger["promotion_reasons"] = dict(promotion_reasons)
    with session_factory() as session, session.begin():
        _set_state(session, state_key, {
            k: (v.isoformat() if v else None)
            for k, v in state.items()})
    return ledger


def _run_shopify(session_factory, now) -> dict:
    """Shopify daily per retailer; mai solleva nel ciclo automazione.

    Orioudh come prima; Perfumemarket collegato 13 Dec 2026 (prima
    store attivo + env ma nessun worker lo eseguiva: 0 offerte).
    Un retailer che fallisce non blocca l'altro ne' il ciclo.
    """
    try:
        from app.workers.shopify_promote import shopify_enabled

        if not shopify_enabled():
            return {"enabled": False}
        out = {"enabled": True}
        for retailer in SHOPIFY_RETAILERS:
            try:
                out[retailer] = _run_shopify_retailer(
                    session_factory, now, retailer)
            except Exception as exc:  # per-retailer isolation
                log.exception("AUTOMATION shopify %s failed", retailer)
                out[retailer] = {"retailer": retailer,
                                 "error": type(exc).__name__}
        return out
    except Exception as exc:  # shopify must never break the cycle
        log.exception("AUTOMATION shopify daily failed")
        return {"enabled": True, "error": type(exc).__name__}



# ---------------------------------------------------------------- cycle
def run_automation_cycle(session_factory, *, now: datetime | None = None) -> dict:
    """One rotation chunk. Returns the outcome dict written to the ledger."""
    now = now or datetime.now(timezone.utc)
    pacing = pacing_config()
    chunk = pacing["chunk"]
    max_minutes = pacing["max_minutes"]
    rss_mb = worker_rss_mb()
    if rss_mb is not None and rss_mb >= RSS_SKIP_MB:
        # 1GB machine shared with uvicorn: never push it into OOM for
        # coverage. Skip this cycle; cursor/mode stay put, next cycle
        # retries. Logged, not ledgered (DB write under memory pressure
        # is exactly what we avoid).
        log.warning("AUTOMATION cycle skipped: worker RSS %sMB >= %sMB",
                    rss_mb, RSS_SKIP_MB)
        return {"mode": "skipped_memory", "rss_mb": rss_mb, "outcomes": {}}
    batch = _load_batch_module()

    with session_factory() as session, session.begin():
        mode_index = _get_state(session, "mode_index", 0)
        mode = MODES[int(mode_index) % len(MODES)]
        cursor = int(_get_state(session, f"cursor:{mode}", 0))
        cooldowns = _get_state(session, "retailer_cooldowns", {}) or {}
        refresh_attempts = _get_state(session, "refresh_attempts", {}) or {}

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
    # Renewals first: protecting published coverage beats new debt.
    refresh, allocation, refresh_blocked = _run_refresh_first(
        session_factory, batch, cooldowns, now, pacing, refresh_attempts)
    if refresh_blocked:
        from app.workers.refresh_first import apply_cooldowns
        cooldowns = apply_cooldowns(cooldowns, refresh_blocked, now)
    discovery_budget = (allocation["discovery_budget"] if allocation
                        else pacing["max_fetches"])

    # Filter cooldown BEFORE chunking: a chunk of cooled-down targets
    # previously wasted the whole cycle and the cursor skipped them.
    eligible = filter_cooldown(all_targets, cooldowns, now)
    targets = chunk_targets(eligible, cursor, chunk) if discovery_budget else []

    if targets:
        outcomes = batch.run_batch(
            session_factory, targets, apply=True,
            max_candidates=pacing["max_candidates"],
            max_fetches=discovery_budget,
            sleep_seconds=pacing["sleep_seconds"],
            deadline=time.monotonic() + max_minutes * 60,
        )
        outcome = {k: int(v) for k, v in sorted(outcomes.items())}
    else:
        outcome = {"discovery_paused": 1} if allocation and \
            allocation["discovery_paused"] else {"no_eligible_targets": 1}

    # ONLY stores that actually blocked rest 6h; never bypassed, never
    # mass-cooldown of innocent retailers (12 Dec evening outage).
    from app.workers.refresh_first import (
        apply_cooldowns, blocked_stores_from_outcomes)
    blocked_slugs, unknown_block = blocked_stores_from_outcomes(outcome)
    if blocked_slugs:
        cooldowns = apply_cooldowns(cooldowns, blocked_slugs, now)
    if unknown_block:
        log.warning("AUTOMATION blocked without store slug; no cooldown "
                    "applied (fail-safe, check run_batch outcomes)")

    rescue = _run_rescue(session_factory, batch, cooldowns, now)
    shopify = _run_shopify(session_factory, now)
    detail = {
        "mode": mode, "cursor_before": cursor,
        "cursor_after": next_cursor(cursor, chunk, len(eligible)),
        "targets_total": len(all_targets), "targets_run": len(targets),
        "outcomes": outcome, "pacing": pacing, "rss_mb": rss_mb,
        "rescue": rescue, "refresh": refresh, "shopify": shopify,
    }
    with session_factory() as session, session.begin():
        _set_state(session, f"cursor:{mode}", detail["cursor_after"])
        _set_state(session, "mode_index", int(mode_index) + 1)
        _set_state(session, "retailer_cooldowns", cooldowns)
        _set_state(session, "refresh_attempts", refresh_attempts)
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
