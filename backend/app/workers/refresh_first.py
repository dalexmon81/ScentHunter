"""Refresh-first: stop published offers expiring faster than renewals.

Diagnosis (12 Dec 2026 evening, published 118 -> 79 in ~3h, coverage
54/548 -> 50/548, Easycosmetic/Sabina last updates 18:37/18:14 CET):

1. The automation cycle NEVER renews. It only alternates fill-holes /
   discovery (new coverage) and run_batch even skips fresh URLs.
   Renewal was left to a separate queue path (postgres_worker enqueues
   refresh jobs every 30 min for offers aged >12h, limit 50) competing
   for the same single worker thread, the same retailers and the same
   1GB machine as discovery. Expansion therefore cannibalised
   maintenance: every offer promoted today becomes a renewal debt
   tomorrow, and at 118 published offers the steady-state debt is
   ~118 renewals/day just to stand still.
2. Refreshing from age 12h doubles that debt: an offer refreshed at
   12h is due again 12h later, i.e. 2 fetches/day/offer (236/day at
   118 offers) to stay continuously fresh. Due at 20h with a 4h
   urgent margin needs ~1.2/day/offer, provided the urgent queue is
   actually drained inside the margin — which is what refresh-first
   guarantees by construction instead of hoping the queue keeps up.
3. Mass-cooldown bug: one blocked retailer put EVERY target's store
   into 6h cooldown (automation applied cooldown to all targets when
   outcome["blocked"] > 0). One block could silence Sabina +
   Parfumzentrum + Easycosmetic together for 6h — consistent with two
   retailers frozen from ~18:15-18:40 while Parfumzentrum still moved
   via the separate refresh queue. Cooldown now applies only to the
   store(s) that actually blocked, reported per-store by run_batch
   ("blocked:<slug>"); a legacy bare "blocked" count with no slug
   cools down NOBODY (fail-safe: never guess, never mass-silence).
4. Cooldown filtering happened AFTER taking the chunk, so a chunk of
   cooled-down targets wasted the whole cycle and the cursor still
   advanced past them. Filter first, then chunk.

Fix contract (pure logic here, IO injected by automation):
- every cycle, BEFORE discovery, plan renewals by expiry: urgent
  (still publishable, <4h left) first, then due (age >=20h), then
  already-expired recovery; earliest expiry first inside each bucket;
- safe throughput per retailer: hard-clamped caps per cycle and per
  retailer, round-robin across retailers so one retailer's backlog
  cannot starve the others, 2s between fetches, blocked retailer
  rests 6h and is never bypassed or retried in a loop;
- discovery gets only the fetch budget refresh leaves behind, and is
  paused for the cycle while urgent renewals remain undrained:
  protecting published coverage beats adding new debt;
- throughput_report() makes sustainability explicit with numbers:
  if required renewals/hour > proven capacity, the verdict is
  "deficit" and max_sustainable_offers says how many published
  offers the current pacing can actually keep fresh — expansion
  beyond that is self-defeating until capacity or success rate rises;
- diagnose_stall() turns "retailer fermo da 3 ore" into named flags
  (stale store, mass-cooldown suspected, no recent cycle, memory
  skips) for the ledger, instead of silent decay.

Kill switch: SCENTHUNTER_REFRESH_FIRST_ENABLED=0 (discovery-only,
the old behaviour). Freshness gate itself is NEVER touched: 24h
publishability stays exactly as is; this module only schedules
renewals earlier and in the right order. No price/offer/shipping is
invented here — renewal goes through the existing legacy fetch and
its matching/promotion gates.
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

FRESHNESS_HOURS = 24  # publishability gate, read-only here
COOLDOWN_HOURS = 6

REFRESH_DEFAULTS = {
    "max_per_cycle": 40,     # renewal fetches per automation cycle
    "max_per_retailer": 16,  # ...of which at most this many per retailer
    "due_age_hours": 20,     # renew from this age (4h margin to expiry)
    "urgent_hours": 4,       # publishable but expiring within this = urgent
}
REFRESH_LIMITS = {  # hard clamps: no env typo can hammer a retailer
    "max_per_cycle": (1, 60),
    "max_per_retailer": (1, 24),
    "due_age_hours": (12, 22),
    "urgent_hours": (1, 8),
}
SLEEP_SECONDS = 2.0  # between fetches, never lowered by env


def refresh_first_enabled(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("SCENTHUNTER_REFRESH_FIRST_ENABLED", "1")).strip().lower() in {
        "1", "true", "yes", "on",
    }


def refresh_config(env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    config = {"enabled": refresh_first_enabled(env)}
    for key, default in REFRESH_DEFAULTS.items():
        raw = str(env.get(f"SCENTHUNTER_REFRESH_{key.upper()}", "")).strip()
        try:
            value = int(raw) if raw else default
        except ValueError:
            value = default
        low, high = REFRESH_LIMITS[key]
        config[key] = min(high, max(low, value))
    config["sleep_seconds"] = SLEEP_SECONDS
    config["cooldown_hours"] = COOLDOWN_HOURS
    return config


def _parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _in_cooldown(cooldowns: dict, slug: str, now: datetime) -> bool:
    until = _parse_dt((cooldowns or {}).get(slug))
    return bool(until and until > now)


def plan_refresh(offers: list[dict], *, now: datetime | None = None,
                 cooldowns: dict | None = None,
                 config: dict | None = None) -> dict:
    """Expiry-ordered renewal plan under per-retailer safe caps.

    offers: dicts with store_slug, url and/or external_product_id,
    captured_at (datetime or ISO), optional status. Returns selected
    rows (annotated bucket/expires_at/age_hours) plus honest counts
    for everything not selected and why.
    """
    now = now or datetime.now(timezone.utc)
    config = config or refresh_config()
    counts: Counter = Counter()
    buckets: dict[str, list[dict]] = {"urgent": [], "due": [], "expired": []}
    seen: set[tuple[str, str]] = set()
    for offer in offers or []:
        slug = str(offer.get("store_slug") or "").strip()
        key_id = str(offer.get("url") or offer.get("external_product_id") or "").strip()
        captured = _parse_dt(offer.get("captured_at"))
        if not slug or not key_id or captured is None:
            counts["invalid"] += 1
            continue
        if str(offer.get("status") or "active") != "active":
            counts["inactive"] += 1
            continue
        if (slug, key_id) in seen:
            counts["duplicate"] += 1
            continue
        seen.add((slug, key_id))
        # A failed offer must not starve the rest of the renewal queue.
        # Backoff is applied only to the same URL; a sole-offer variant
        # expiring in under one hour is always retried first.
        last_attempt = _parse_dt(offer.get("last_attempt_at"))
        age_h = (now - captured).total_seconds() / 3600
        expires_at = captured + timedelta(hours=FRESHNESS_HOURS)
        left_h = (expires_at - now).total_seconds() / 3600
        if (last_attempt is not None
                and (now - last_attempt).total_seconds() < 45 * 60
                and left_h >= 1):
            counts["attempt_backoff"] += 1
            continue
        expires_at = captured + timedelta(hours=FRESHNESS_HOURS)
        left_h = (expires_at - now).total_seconds() / 3600
        if age_h < config["due_age_hours"]:
            counts["not_due"] += 1
            continue
        bucket = ("expired" if left_h <= 0
                  else "urgent" if left_h <= config["urgent_hours"] else "due")
        row = dict(offer, store_slug=slug, bucket=bucket,
                   age_hours=round(age_h, 2),
                   hours_left=round(left_h, 2),
                   expires_at=expires_at.isoformat())
        if _in_cooldown(cooldowns or {}, slug, now):
            counts[f"cooldown_{bucket}"] += 1
            continue
        buckets[bucket].append(row)
        counts[bucket] += 1

    # EDF + sole-offer priority, round-robin across retailers (13 Dec
    # Hawas fix, reconciled with fairness): pure round-robin plus a
    # 4-minute execution deadline starved the tail of the urgent queue
    # (Hawas Kobra, sole offer, expired unattempted), while strict EDF
    # lets one retailer's backlog starve the others. Hybrid: each
    # retailer's queue is sorted sole-offer first, then earliest
    # expiry; selection proceeds in rounds taking at most one offer
    # per retailer per round, retailers ordered within each round by
    # their head's (sole_offer, expires_at) priority. So the sole /
    # earliest-expiring offer overall goes first, no retailer waits
    # behind another's whole backlog, and per-retailer caps apply.
    selected: list[dict] = []
    per_retailer: Counter = Counter()
    deferred: Counter = Counter()
    for bucket in ("urgent", "due", "expired"):
        by_store: dict[str, list[dict]] = defaultdict(list)
        for row in sorted(buckets[bucket],
                          key=lambda r: (0 if r.get("sole_offer") else 1,
                                         r["expires_at"])):
            by_store[row["store_slug"]].append(row)
        while any(by_store.values()):
            heads = sorted(
                (q[0] for q in by_store.values() if q),
                key=lambda r: (0 if r.get("sole_offer") else 1,
                               r["expires_at"], r["store_slug"]))
            for head in heads:
                slug = head["store_slug"]
                row = by_store[slug].pop(0)
                if (len(selected) >= config["max_per_cycle"]
                        or per_retailer[slug] >= config["max_per_retailer"]):
                    deferred[bucket] += 1
                    continue
                selected.append(row)
                per_retailer[slug] += 1
    return {
        "selected": selected,
        "counts": dict(counts),
        "deferred": dict(deferred),
        "per_retailer": dict(per_retailer),
        "urgent_deferred": deferred.get("urgent", 0)
        + counts.get("cooldown_urgent", 0),
    }


def allocate_budget(max_fetches: int, plan: dict) -> dict:
    """Split the cycle fetch budget: renewals first, discovery leftover.

    Discovery pauses entirely while urgent renewals could not be
    drained within safe caps — adding new offers while published ones
    expire is the exact failure of 12 Dec evening. Pausing discovery
    never raises renewal caps: retailer safety outranks speed.
    """
    max_fetches = max(0, int(max_fetches))
    refresh_budget = min(len(plan.get("selected", [])), max_fetches)
    urgent_deferred = int(plan.get("urgent_deferred", 0))
    discovery_budget = 0 if urgent_deferred else max_fetches - refresh_budget
    return {
        "refresh_budget": refresh_budget,
        "discovery_budget": discovery_budget,
        "discovery_paused": bool(urgent_deferred),
        "reason": "urgent_renewals_undrained" if urgent_deferred else "ok",
    }


def throughput_report(published: int, *, config: dict | None = None,
                      cycles_per_hour: float = 3.0,
                      success_rate: float = 0.8) -> dict:
    """Can current pacing keep `published` offers fresh? Numbers, no hope.

    Steady state: each offer must be renewed once per due_age_hours
    interval, so required successes/hour = published / due_age_hours.
    Capacity = per-cycle cap x cycles/hour x observed success rate
    (period = cycle work + 15min sleep, so ~3 cycles/hour, not 4).
    """
    config = config or refresh_config()
    due = config["due_age_hours"]
    required = published / due if due else float("inf")
    capacity = config["max_per_cycle"] * cycles_per_hour * success_rate
    return {
        "published": published,
        "due_age_hours": due,
        "required_renewals_per_hour": round(required, 2),
        "required_renewals_per_day": round(required * 24),
        "capacity_successes_per_hour": round(capacity, 2),
        "max_sustainable_offers": int(capacity * due),
        "verdict": "sustainable" if capacity >= required else "deficit",
    }


def blocked_stores_from_outcomes(outcomes: dict) -> tuple[list[str], bool]:
    """Per-store blocks from run_batch outcomes ("blocked:<slug>").

    Returns (slugs, unknown_block). A bare legacy "blocked" count
    without slugs yields unknown_block=True and NO slugs: the old
    behaviour cooled down every target's store for 6h on one block;
    guessing which store blocked would repeat that outage.
    """
    slugs = sorted(k.split(":", 1)[1] for k, v in (outcomes or {}).items()
                   if k.startswith("blocked:") and v)
    unknown = bool((outcomes or {}).get("blocked")) and not slugs
    return slugs, unknown


def apply_cooldowns(cooldowns: dict, blocked_slugs: list[str],
                    now: datetime, hours: int = COOLDOWN_HOURS) -> dict:
    """Cooldown ONLY the stores that actually blocked. Never bypassed."""
    updated = dict(cooldowns or {})
    for slug in blocked_slugs or []:
        updated[slug] = (now + timedelta(hours=hours)).isoformat()
    return updated


def diagnose_stall(last_update_by_store: dict, *, now: datetime | None = None,
                   cooldowns: dict | None = None,
                   last_cycle_at=None, memory_skips: int = 0,
                   stale_minutes: int = 120) -> dict:
    """Name why retailers look frozen, for the ledger and the report."""
    now = now or datetime.now(timezone.utc)
    flags: list[str] = []
    stale: dict[str, int] = {}
    for slug, updated in sorted((last_update_by_store or {}).items()):
        parsed = _parse_dt(updated)
        if parsed is None:
            flags.append(f"no_update_recorded:{slug}")
            continue
        minutes = int((now - parsed).total_seconds() // 60)
        if minutes >= stale_minutes:
            stale[slug] = minutes
            flags.append(f"stale_store:{slug}:{minutes}m")
    active_cooldowns = [s for s in (cooldowns or {})
                        if _in_cooldown(cooldowns, s, now)]
    if len(active_cooldowns) >= 2:
        # Two+ retailers cooling together is the mass-cooldown signature
        # (or a real multi-retailer block: either way, say it out loud).
        flags.append("multi_store_cooldown:" + ",".join(sorted(active_cooldowns)))
    last_cycle = _parse_dt(last_cycle_at)
    if last_cycle is None:
        flags.append("no_cycle_recorded")
    elif (now - last_cycle).total_seconds() >= stale_minutes * 60:
        flags.append(f"no_recent_cycle:{int((now-last_cycle).total_seconds()//60)}m")
    if memory_skips:
        flags.append(f"memory_skips:{memory_skips}")
    return {"stale_minutes_by_store": stale,
            "active_cooldowns": sorted(active_cooldowns), "flags": flags}
