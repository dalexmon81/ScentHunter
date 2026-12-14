"""Transactional PostgreSQL queue with an optional safe legacy-backlog cutover."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from sqlalchemy import Column, DateTime, Integer, JSON, MetaData, String, Table, Text, Uuid, case, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import database_url, make_engine

MAX_ATTEMPTS = 5
STALE_AFTER_SECONDS = 900
# A refresh job that has waited this long while the worker is alive is being
# starved by the strict discover-first priority: discovery pages
# self-replenish (each full page enqueues the next one), so a single-threaded
# worker can spend days on discover without ever reaching refresh. Aged
# refresh jobs therefore jump the queue. 1h is far below the 24h
# offer-freshness gate and far above the 30 min refresh-scheduling interval.
REFRESH_STARVATION_AFTER_SECONDS = 3600
# Fairness between queue stages (see claim_next): strict stage priority lets
# self-seeding discovery starve refresh forever -- every full discover page
# enqueues the next one, so the discover queue never empties and a refresh
# job queued on 2026-12-06 was still waiting with 0 attempts three days
# later. After this many consecutive discover claims the oldest queued
# refresh gets its turn, then the streak resets.
REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS = 5
_FAIRNESS_STREAK_KEY = "queue-fairness:discover-streak"
# Same structural starvation, one stage lower: fetch is priority 2 (after
# discover 0 and refresh 1), so while the discover queue never empties --
# and refresh keeps getting its own fair turns -- a fetch job is never
# claimed at all. The Hawas Kobra fetch queued 2026-12-10 06:52 was still
# waiting at noon the same day while discover advanced and refresh
# completed, and the fetch queue sat at ~992 queued / 0 running for hours.
# After this many consecutive claims that are not a fetch, the oldest
# queued fetch gets its turn, then the streak resets. A refresh turn still
# outranks a fetch turn when both are due, because refresh protects the
# 24h freshness gate of already-published offers.
FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS = 5
_FAIRNESS_NON_FETCH_STREAK_KEY = "queue-fairness:non-fetch-streak"
_ALLOWED_STAGES = {"discover", "fetch", "refresh"}
_metadata = MetaData()
_jobs = Table(
    "ingestion_queue_jobs", _metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("stage", String(24), nullable=False), Column("payload", JSON, nullable=False),
    Column("dedupe_key", String(64), nullable=False), Column("status", String(16), nullable=False),
    Column("attempts", Integer, nullable=False), Column("max_attempts", Integer, nullable=False),
    Column("available_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)), Column("finished_at", DateTime(timezone=True)),
    Column("worker_id", String(200)), Column("last_error", Text),
)
_schedule = Table(
    "ingestion_queue_schedule", _metadata,
    Column("schedule_key", String(200), primary_key=True),
    Column("scheduled_day", String(10), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
# Canonical retailer stores (see app.models.Store): only the id, slug and
# status columns are needed here, to decide in claim_next whether a queued
# job's store can do any work at all.
_stores = Table(
    "stores", _metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("slug", String(180), nullable=False),
    Column("status", String(24), nullable=False),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def queue_min_created_at(environ=None) -> datetime | None:
    """Cut off legacy discovery/fetch work while keeping known-offer refreshes eligible."""
    env = os.environ if environ is None else environ
    raw = str(env.get("SCENTHUNTER_QUEUE_MIN_CREATED_AT") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise RuntimeError(
            "SCENTHUNTER_QUEUE_MIN_CREATED_AT must be an ISO-8601 timestamp with timezone"
        ) from None
    if value.tzinfo is None or value.utcoffset() is None:
        raise RuntimeError(
            "SCENTHUNTER_QUEUE_MIN_CREATED_AT must include a timezone"
        )
    return value.astimezone(timezone.utc)


def _require_postgresql() -> None:
    from sqlalchemy.engine import make_url
    if make_url(database_url()).get_backend_name() != "postgresql":
        raise RuntimeError("PostgreSQL ingestion queue requires the canonical PostgreSQL database")


def _serialize(payload: Mapping[str, Any]) -> tuple[dict, str]:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a JSON object")
    raw = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return json.loads(raw), hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _daily_dedupe_key(payload_dedupe_key: str, schedule_key: str, day: str) -> str:
    """Give each scheduled day its own queue identity.

    A pre-cutover queued job may be intentionally ineligible for claiming. It
    must not deduplicate and block the next day's fresh discovery job forever.
    """
    material = "\0".join((schedule_key, day, payload_dedupe_key))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def enqueue(stage: str, payload: Mapping[str, Any]) -> str:
    if stage not in _ALLOWED_STAGES:
        raise ValueError(f"unsupported ingestion stage: {stage}")
    _require_postgresql()
    value, dedupe = _serialize(payload)
    engine = make_engine()
    try:
        with engine.begin() as conn:
            inserted = conn.execute(
                pg_insert(_jobs).values(
                    id=uuid.uuid4(), stage=stage, payload=value, dedupe_key=dedupe,
                    status="queued", attempts=0, max_attempts=MAX_ATTEMPTS,
                    available_at=_now(), created_at=_now(),
                ).on_conflict_do_nothing(
                    index_elements=[_jobs.c.stage, _jobs.c.dedupe_key],
                    index_where=text("status IN ('queued','running')"),
                ).returning(_jobs.c.id)
            ).scalar_one_or_none()
            if inserted is not None:
                return str(inserted)
            existing = conn.execute(select(_jobs.c.id).where(
                _jobs.c.stage == stage, _jobs.c.dedupe_key == dedupe,
                _jobs.c.status.in_(("queued", "running")),
            ).order_by(_jobs.c.created_at).limit(1)).scalar_one_or_none()
            if existing is None:
                raise RuntimeError("queue deduplication conflict could not be resolved")
            return str(existing)
    finally:
        engine.dispose()


def enqueue_daily_once(schedule_key: str, stage: str, payload: Mapping[str, Any], day: str) -> str | None:
    if stage not in _ALLOWED_STAGES:
        raise ValueError(f"unsupported ingestion stage: {stage}")
    _require_postgresql()
    value, payload_dedupe = _serialize(payload)
    dedupe = _daily_dedupe_key(payload_dedupe, schedule_key, day)
    engine = make_engine()
    try:
        with engine.begin() as conn:
            scheduled = conn.execute(pg_insert(_schedule).values(
                schedule_key=schedule_key, scheduled_day=day, updated_at=_now()
            ).on_conflict_do_update(
                index_elements=[_schedule.c.schedule_key],
                set_={"scheduled_day": day, "updated_at": _now()},
                where=_schedule.c.scheduled_day != day,
            ).returning(_schedule.c.schedule_key)).scalar_one_or_none()
            # The schedule row may already be marked for today even though its
            # old payload-only queue job is pre-cutover and cannot be claimed.
            # Continue to insert the day-scoped job; its dedupe key preserves
            # same-day idempotency without allowing the stale row to block it.
            job_id = uuid.uuid4()
            inserted = conn.execute(pg_insert(_jobs).values(
                id=job_id, stage=stage, payload=value, dedupe_key=dedupe,
                status="queued", attempts=0, max_attempts=MAX_ATTEMPTS,
                available_at=_now(), created_at=_now(),
            ).on_conflict_do_nothing(
                index_elements=[_jobs.c.stage, _jobs.c.dedupe_key],
                index_where=text("status IN ('queued','running')"),
            ).returning(_jobs.c.id)).scalar_one_or_none()
            if inserted is not None:
                return str(inserted)
            existing = conn.execute(select(_jobs.c.id).where(
                _jobs.c.stage == stage, _jobs.c.dedupe_key == dedupe,
                _jobs.c.status.in_(("queued", "running")),
            ).order_by(_jobs.c.created_at).limit(1)).scalar_one_or_none()
            return str(existing) if existing is not None else None
    finally:
        engine.dispose()


def _refresh_turn_due(discover_streak: int) -> bool:
    """True once the worker has claimed this many discover jobs in a row."""
    return discover_streak >= REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS


def _fetch_turn_due(non_fetch_streak: int) -> bool:
    """True once the worker has claimed this many non-fetch jobs in a row."""
    return non_fetch_streak >= FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS


def _next_non_fetch_streak(claimed_stage: str, non_fetch_streak: int) -> int:
    """Advance the consecutive-non-fetch counter after a claim.

    A discover or refresh claim extends the streak; only a fetch claim
    resets it. Unlike the discover streak, a refresh claim does NOT reset
    this counter: refresh already gets its own fair turns, and resetting
    here would let the refresh cadence (one turn every five discovers)
    keep the fetch streak below its threshold forever.
    """
    if claimed_stage == "fetch":
        return 0
    return non_fetch_streak + 1


def _next_discover_streak(claimed_stage: str, discover_streak: int) -> int:
    """Advance the consecutive-discover counter after a claim.

    A discover claim extends the streak; any other claimed stage (refresh or
    fetch) resets it, because claiming a lower-priority stage means the
    discover backlog was empty at that moment.
    """
    if claimed_stage == "discover":
        return discover_streak + 1
    return 0


def _stage_priority(refresh_due: bool, fetch_due: bool = False):
    """ORDER BY key for claim_next.

    Normally discover first, refresh second, fetch last. When a refresh turn
    is due, the oldest queued refresh jumps ahead of discover so a
    self-seeding discovery backlog cannot starve it forever. When a fetch
    turn is due, the oldest queued fetch jumps ahead of discover for the
    same reason. When both turns are due at once, refresh outranks fetch:
    refresh protects the 24h freshness gate of already-published offers,
    while fetch creates new ones.
    """
    if refresh_due and fetch_due:
        return case(
            (_jobs.c.stage == "refresh", 0),
            (_jobs.c.stage == "fetch", 1),
            else_=2,
        )
    if refresh_due:
        return case(
            (_jobs.c.stage == "refresh", 0),
            (_jobs.c.stage == "discover", 1),
            else_=2,
        )
    if fetch_due:
        return case(
            (_jobs.c.stage == "fetch", 0),
            (_jobs.c.stage == "refresh", 1),
            else_=2,
        )
    return case(
        (_jobs.c.stage == "discover", 0),
        (_jobs.c.stage == "refresh", 1),
        else_=2,
    )


def _read_streak(conn, key: str) -> int:
    """Read a fairness counter from the schedule ledger.

    Reuses the existing ingestion_queue_schedule table under a dedicated key
    (no migration): for these keys only, the scheduled_day column holds the
    count as a decimal string instead of a calendar day. The keys never
    collide with the per-store fairness keys ("queue-store:<store_id>") or
    the daily-discovery keys ("schedule:<store>:daily-discovery"), and the
    claim fairness join only matches "queue-store:" keys. A missing or
    unreadable row means "no streak yet".
    """
    row = conn.execute(
        select(_schedule.c.scheduled_day)
        .where(_schedule.c.schedule_key == key)
    ).scalar_one_or_none()
    if row is None:
        return 0
    try:
        return max(0, int(str(row).strip()))
    except ValueError:
        return 0


def _write_streak(conn, key: str, value: int) -> None:
    conn.execute(pg_insert(_schedule).values(
        schedule_key=key,
        scheduled_day=str(value),
        updated_at=_now(),
    ).on_conflict_do_update(
        index_elements=[_schedule.c.schedule_key],
        set_={"scheduled_day": str(value), "updated_at": _now()},
    ))


def _read_discover_streak(conn) -> int:
    """Read the consecutive-discover-claim counter from the schedule ledger."""
    return _read_streak(conn, _FAIRNESS_STREAK_KEY)


def _write_discover_streak(conn, discover_streak: int) -> None:
    _write_streak(conn, _FAIRNESS_STREAK_KEY, discover_streak)


def _read_non_fetch_streak(conn) -> int:
    """Read the consecutive-non-fetch-claim counter from the schedule ledger."""
    return _read_streak(conn, _FAIRNESS_NON_FETCH_STREAK_KEY)


def _write_non_fetch_streak(conn, non_fetch_streak: int) -> None:
    _write_streak(conn, _FAIRNESS_NON_FETCH_STREAK_KEY, non_fetch_streak)


def _store_status_claimable(status: str | None) -> bool:
    """True when a job for a store with this status may be claimed.

    None means the store row is unknown (no matching row, or no store_id in
    the payload): claimable, fail closed to the previous behaviour, and let
    the handler raise as before. Only a known non-active status (for
    example "quarantined") blocks the claim.
    """
    return status is None or status == "active"


def _active_store_condition(store_table):
    """SQL filter: skip jobs whose store exists but is not active.

    Every stage handler (legacy discovery/fetch/refresh and the Notino
    handlers) raises ValueError before doing any work when the job's store
    is not active, and that failure is terminal at the first attempt. The
    fetch queue head is dominated by quarantined stores (diagnosis run
    #15: notino-fr 82 jobs, bplatz 51), so after the PR #1142 fair claim
    started working, every fetch turn was spent on a job that failed
    immediately -- fetch completed stuck at 2081 while failures grew to
    115. Skipping these jobs in claim_next costs no turn and no attempt:
    the job stays queued, so it becomes claimable again if the store is
    reactivated. Nothing is deleted and no store is reactivated here.
    """
    return or_(
        store_table.c.id.is_(None),
        store_table.c.status == "active",
    )


def claim_next(worker_id: str) -> dict[str, Any] | None:
    _require_postgresql()
    engine = make_engine()
    try:
        with engine.begin() as conn:
            conditions = [
                _jobs.c.status == "queued",
                _jobs.c.available_at <= _now(),
            ]
            starvation_cutoff = _now() - timedelta(seconds=REFRESH_STARVATION_AFTER_SECONDS)
            minimum_created_at = queue_min_created_at()
            if minimum_created_at is not None:
                # Keep current-offer refreshes flowing across the cutover. The
                # legacy backlog consists of discovery/fetch work; refresh jobs
                # target already-known canonical offers and are safe to drain.
                conditions.append(or_(
                    _jobs.c.created_at >= minimum_created_at,
                    _jobs.c.stage == "refresh",
                ))
            # Refresh fairness: after N consecutive discover claims, the
            # oldest queued refresh gets its turn even while the discover
            # queue is non-empty (see REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS).
            # Fetch fairness is the same idea one stage lower: after N
            # consecutive non-fetch claims, the oldest queued fetch gets
            # its turn even while discover and refresh keep flowing (see
            # FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS). Both streaks live in
            # the schedule ledger and are updated in the same transaction
            # as the claim below.
            discover_streak = _read_discover_streak(conn)
            refresh_due = _refresh_turn_due(discover_streak)
            non_fetch_streak = _read_non_fetch_streak(conn)
            fetch_due = _fetch_turn_due(non_fetch_streak)
            # The existing schedule table also stores per-retailer claim times.
            # Missing timestamps sort first, so a retailer that has not recently
            # received work gets its turn before one with a large backlog.
            fairness = _schedule.alias("queue_store_fairness")
            store_key = func.concat("queue-store:", func.json_extract_path_text(_jobs.c.payload, "store_id"))
            # Skip jobs of inactive stores (see _active_store_condition):
            # their handlers fail terminally at the first attempt, so
            # claiming them only wastes a worker turn. The store id in the
            # payload is text; compare it against the uuid cast to text so
            # a missing or malformed store_id simply finds no store row and
            # the job stays claimable (fail closed).
            store = _stores.alias("queue_claim_store")
            row = conn.execute(
                select(_jobs)
                .select_from(_jobs.outerjoin(
                    fairness, fairness.c.schedule_key == store_key
                ).outerjoin(
                    store,
                    store.c.id.cast(Text) == func.json_extract_path_text(_jobs.c.payload, "store_id"),
                ))
                .where(*conditions, _active_store_condition(store))
                .order_by(
                    # Aged refresh jobs jump the queue: without this, strict
                    # discover-first priority plus self-replenishing discovery
                    # pages starve refresh indefinitely (observed 2026-12-06
                    # -> 2026-12-09: 57 refresh jobs queued, attempts=0).
                    case(
                        ((_jobs.c.stage == "refresh") & (_jobs.c.created_at <= starvation_cutoff), 0),
                        else_=1,
                    ),
                    _stage_priority(refresh_due, fetch_due),
                    fairness.c.updated_at.asc().nulls_first(),
                    _jobs.c.available_at, _jobs.c.created_at, _jobs.c.id,
                )
                .with_for_update(of=_jobs, skip_locked=True).limit(1)
            ).mappings().first()
            if row is None:
                return None
            now = _now()
            conn.execute(_jobs.update().where(_jobs.c.id == row["id"]).values(
                status="running", attempts=_jobs.c.attempts + 1,
                started_at=now, finished_at=None, worker_id=worker_id, last_error=None,
            ))
            _write_discover_streak(
                conn, _next_discover_streak(str(row["stage"]), discover_streak)
            )
            _write_non_fetch_streak(
                conn, _next_non_fetch_streak(str(row["stage"]), non_fetch_streak)
            )
            store_id = str((row["payload"] or {}).get("store_id") or "").strip()
            if store_id:
                # Reuse the already-migrated schedule ledger; no schema change
                # or production migration is required for fair retailer turns.
                conn.execute(pg_insert(_schedule).values(
                    schedule_key=f"queue-store:{store_id}",
                    scheduled_day="fairness",
                    updated_at=now,
                ).on_conflict_do_update(
                    index_elements=[_schedule.c.schedule_key],
                    set_={"scheduled_day": "fairness", "updated_at": now},
                ))
            result = dict(row)
            result.update(status="running", attempts=int(row["attempts"]) + 1,
                          started_at=now, worker_id=worker_id)
            return result
    finally:
        engine.dispose()



def heartbeat(job_id: str, worker_id: str) -> bool:
    """Extend a running job lease while its synchronous handler is still active.

    The queue's existing started_at column is the lease timestamp for running
    rows. Ingestion run records retain the actual business-operation start time.
    """
    _require_postgresql()
    engine = make_engine()
    try:
        with engine.begin() as conn:
            result = conn.execute(_jobs.update().where(
                _jobs.c.id == uuid.UUID(str(job_id)),
                _jobs.c.status == "running",
                _jobs.c.worker_id == worker_id,
            ).values(started_at=_now()))
            return result.rowcount == 1
    finally:
        engine.dispose()

def finish(job_id: str) -> None:
    _require_postgresql()
    engine = make_engine()
    try:
        with engine.begin() as conn:
            result = conn.execute(_jobs.update().where(
                _jobs.c.id == uuid.UUID(str(job_id)), _jobs.c.status == "running"
            ).values(status="completed", finished_at=_now(), worker_id=None))
            if result.rowcount != 1:
                raise RuntimeError("job is not currently running")
    finally:
        engine.dispose()


def fail_or_retry(
    job_id: str, attempts: int, error: str, *, retryable: bool = True,
    retry_after_seconds: int | None = None, cooldown_store_id: str | None = None,
) -> str:
    _require_postgresql()
    terminal = not retryable or attempts >= MAX_ATTEMPTS
    status = "failed" if terminal else "queued"
    now = _now()
    backoff_seconds = min(900, 2 ** attempts * 15)
    if retry_after_seconds is not None:
        try:
            backoff_seconds = max(backoff_seconds, min(3600, max(0, int(retry_after_seconds))))
        except (TypeError, ValueError):
            pass
    available = now if terminal else now + timedelta(seconds=backoff_seconds)
    engine = make_engine()
    try:
        with engine.begin() as conn:
            result = conn.execute(_jobs.update().where(
                _jobs.c.id == uuid.UUID(str(job_id)), _jobs.c.status == "running"
            ).values(status=status, available_at=available,
                     finished_at=now if terminal else None, worker_id=None,
                     last_error=str(error)[:4000]))
            if result.rowcount != 1:
                raise RuntimeError("job is not currently running")
            # A retailer-wide Retry-After applies to its sibling discovery/fetch
            # jobs too. Keep the cooldown scoped to the same store ID.
            if not terminal and retry_after_seconds is not None and cooldown_store_id:
                conn.execute(text("""
                    UPDATE ingestion_queue_jobs
                    SET available_at = GREATEST(available_at, :available_at)
                    WHERE payload->>'store_id' = :store_id
                      AND stage IN ('discover', 'fetch')
                      AND status = 'queued'
                """), {"available_at": available, "store_id": str(cooldown_store_id)})
        return status
    finally:
        engine.dispose()


def recover_stale() -> int:
    _require_postgresql()
    now = _now()
    cutoff = now - timedelta(seconds=STALE_AFTER_SECONDS)
    engine = make_engine()
    try:
        with engine.begin() as conn:
            result = conn.execute(text("""
                UPDATE ingestion_queue_jobs
                SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
                    available_at = :now,
                    finished_at = CASE WHEN attempts >= max_attempts THEN :now ELSE NULL END,
                    worker_id = NULL,
                    last_error = 'worker heartbeat expired; job returned to queue'
                WHERE status = 'running' AND started_at < :cutoff
            """), {"now": now, "cutoff": cutoff})
            return int(result.rowcount or 0)
    finally:
        engine.dispose()
