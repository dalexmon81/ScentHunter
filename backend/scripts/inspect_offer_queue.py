"""Read-only inspection of the ScentHunter ingestion queue.

Answers one question: why did the targeted refresh workflow queue
0 refresh jobs for parfumzentrum-de and sabina-es (run #1, 2026-12-09),
even though the Fly worker machine is started and 13 + 11 active offers
for those stores are stale (diagnosis run #2, 2026-12-09)?

The investigation (code reading only) left three hypotheses:

- H1: refresh jobs already exist in the queue (``queued``/``running``)
  from an earlier scheduling. ``enqueue`` deduplicates on
  ``(stage, dedupe_key)`` while a job is queued/running, so a later
  scheduling creates nothing new — and the refresh workflow only
  counts jobs created in the last hour, so older queued jobs are
  invisible to it. The worker may also not be consuming: it takes
  one job at a time and ``discover`` outranks ``refresh``.
- H2: the scheduler's SELECT returns 0 rows because the offers have
  ``external_product_id`` NULL.
- H3: the scheduler raises an exception that is swallowed by its
  ``except Exception: log.exception(...)``.

This script runs only the eight SELECTs that distinguish them:

- Q1: queue depth by stage/status.
- Q2: refresh jobs for parfumzentrum-de / sabina-es, any age.
- Q3: scheduler eligibility per store (mirrors
  ``_schedule_active_offer_refresh`` in
  ``backend/app/workers/postgres_worker.py``).
- Q4: jobs currently running (what the worker is doing now).
- Q5: most recently terminally failed fetch jobs, with store, product
  URL, attempts and the recorded error (added 2026-12-11: after the
  fetch fair-claim fix of PR #1142 the worker claims fetch jobs
  again, but the claimed ones end failed instead of completed, so
  the queue drains through failures, not through new offers).
- Q6: head of the queued fetch backlog per store (oldest queued
  fetch job per store, so the next claimed jobs are known in
  advance).
- Q7: queued fetch jobs split by the claim cutoff
  (``SCENTHUNTER_QUEUE_MIN_CREATED_AT`` = 2026-11-23T08:27:00Z in
  ``fly.toml``): jobs created before it are never claimable, so only
  the post-cutoff part of the backlog can ever drain.

Read-only by construction, same pattern as
``backend/scripts/diagnose_offer_freshness.py`` (fixed by PR #1122):
the catalog is opened through a PostgreSQL connection the server
enforces as read-only (``default_transaction_read_only=on``, two
layers because poolers silently discard the ``options`` startup
parameter), verified on the very connection that runs the queries,
fail-closed. It issues SELECT statements only and never starts an
ingestion, seed, promotion or feed download.

Run it on the Fly app machine, where the catalog URL is configured::

    cd /app/backend
    PYTHONPATH=/app/backend PYTHONDONTWRITEBYTECODE=1 \\
        /app/.venv/bin/python /tmp/inspect_offer_queue.py

The JSON report goes to stdout; a short human summary goes to stderr.
PostgreSQL only: the queries use PostgreSQL JSON operators.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import create_engine, event, make_url, text
from sqlalchemy.orm import Session

from app.db import database_url

# Q3 includes deloox-be as a control: its 33 stale offers are the
# oldest, so the scheduler (oldest first, limit 200) would pick them
# before the other two stores.
Q1_QUEUE_BY_STAGE_STATUS = """
SELECT stage, status, COUNT(*) AS jobs
FROM ingestion_queue_jobs
GROUP BY stage, status
ORDER BY stage, status
"""

Q2_REFRESH_JOBS_FOR_STORES = """
SELECT j.id, j.status, j.attempts, j.created_at, j.started_at,
       j.available_at, j.worker_id,
       j.payload->>'store_id' AS payload_store_id,
       s.slug AS store_slug, s.status AS store_status,
       j.payload->>'external_product_id' AS external_product_id,
       left(j.last_error, 200) AS last_error
FROM ingestion_queue_jobs j
LEFT JOIN stores s ON s.id = (j.payload->>'store_id')::uuid
WHERE j.stage = 'refresh' AND s.slug IN ('parfumzentrum-de', 'sabina-es')
ORDER BY j.created_at DESC
LIMIT 50
"""

Q3_SCHEDULER_ELIGIBILITY = """
SELECT s.slug,
       count(*) AS eligible_offers,
       count(o.external_product_id) AS with_external_id,
       count(*) - count(o.external_product_id) AS null_external_id
FROM offers o JOIN stores s ON s.id = o.store_id
WHERE s.status = 'active'
  AND s.slug IN ('parfumzentrum-de', 'sabina-es', 'deloox-be')
  AND o.status = 'active'
GROUP BY s.slug
ORDER BY s.slug
"""

Q4_RUNNING_JOBS = """
SELECT j.id, j.stage, j.created_at, j.started_at, j.worker_id, j.attempts,
       j.payload->>'store_id' AS payload_store_id,
       s.slug AS store_slug, s.status AS store_status,
       left(j.last_error, 200) AS last_error
FROM ingestion_queue_jobs j
LEFT JOIN stores s ON s.id = (j.payload->>'store_id')::uuid
WHERE j.status = 'running'
ORDER BY j.started_at
LIMIT 5
"""

# Q5: the fetch jobs that died most recently. A fetch job only reaches
# status 'failed' when it is terminal: either its handler raised a
# non-retryable error (ValueError/TypeError/LookupError in
# postgres_worker.py: store not active, missing external id, or the
# product page no longer resolves) on any attempt, or it exhausted
# MAX_ATTEMPTS (5) on a retryable error. Retryable failures go back to
# 'queued' with backoff, so they never appear here until the 5th miss.
Q5_FAILED_FETCH_JOBS = """
SELECT j.id, j.status, j.attempts, j.created_at, j.finished_at,
       j.payload->>'store_id' AS payload_store_id,
       s.id::text AS matched_store_id,
       s.slug AS store_slug,
       s.status AS store_status,
       j.payload->>'external_product_id' AS external_product_id,
       left(j.last_error, 500) AS last_error
FROM ingestion_queue_jobs j
LEFT JOIN stores s ON s.id = (j.payload->>'store_id')::uuid
WHERE j.stage = 'fetch' AND j.status = 'failed'
ORDER BY j.finished_at DESC NULLS LAST, j.created_at DESC
LIMIT 20
"""

# Q6: head of the queued fetch backlog, per store. claim_next takes the
# oldest claimable fetch job first, so these are the jobs the worker
# will pick up next (oldest created_at per store, post-cutoff only in
# practice because of the claim filter in Q7).
Q6_QUEUED_FETCH_BY_STORE = """
SELECT s.slug AS store_slug, COUNT(*) AS queued_jobs,
       MIN(j.created_at) AS oldest_created_at,
       MAX(j.created_at) AS newest_created_at
FROM ingestion_queue_jobs j
LEFT JOIN stores s ON s.id = (j.payload->>'store_id')::uuid
WHERE j.stage = 'fetch' AND j.status = 'queued'
GROUP BY s.slug
ORDER BY oldest_created_at
"""

# Q7: how much of the queued fetch backlog can ever be claimed. The
# cutoff below is the same value as SCENTHUNTER_QUEUE_MIN_CREATED_AT
# in fly.toml; claim_next refuses older fetch/discover jobs (refresh
# is exempt), so the pre-cutoff part of the backlog is inert by design.
Q7_FETCH_CUTOFF_SPLIT = """
SELECT
  COUNT(*) FILTER (WHERE j.created_at < '2026-11-23T08:27:00Z') AS queued_pre_cutoff,
  COUNT(*) FILTER (WHERE j.created_at >= '2026-11-23T08:27:00Z') AS queued_post_cutoff
FROM ingestion_queue_jobs j
WHERE j.stage = 'fetch' AND j.status = 'queued'
"""

# Q8: global queue fairness counters. These two values decide when the
# worker gives refresh and fetch a turn despite a continuously non-empty
# discover queue. Read-only inspection only.
Q8_FAIRNESS_COUNTERS = """
SELECT schedule_key, scheduled_day AS counter_value, updated_at
FROM ingestion_queue_schedule
WHERE schedule_key IN (
  'queue-fairness:discover-streak',
  'queue-fairness:non-fetch-streak'
)
ORDER BY schedule_key
"""



def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat() if value.tzinfo else value.replace(tzinfo=timezone.utc).isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def _read_only_engine():
    """Build the catalog engine with server-side read-only enforcement.

    Same two-layer pattern as ``diagnose_offer_freshness.py`` (PR #1122):
    the ``options`` URL parameter asks libpq to set
    ``default_transaction_read_only`` at connect time, and a ``connect``
    event runs ``SET default_transaction_read_only = on`` as a plain SQL
    statement on every new DBAPI connection, because poolers silently
    discard the ``options`` startup parameter. The setting is verified
    on the very connection that runs the queries (see
    ``_run_postgresql_inspection``); if verification fails the run
    aborts before any query (fail-closed). The script deliberately
    does not use the shared engine factory, whose engines are
    read-write: read-only must be explicit here.
    """
    url = make_url(database_url())
    if url.get_backend_name() != "postgresql":
        raise RuntimeError(
            "Unsupported catalog database dialect: "
            f"{url.get_backend_name()}. This inspection is PostgreSQL only."
        )
    url = url.update_query_dict({"options": "-c default_transaction_read_only=on"})
    engine = create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=0, pool_recycle=1800)

    @event.listens_for(engine, "connect")
    def _enforce_session_read_only(dbapi_connection, _connection_record):
        # Plain SET (session scope): applies immediately, survives
        # transaction rollback, and reaches the server through any
        # pooler. The commit only closes the implicit transaction
        # the SET opened, leaving the connection clean for
        # SQLAlchemy; the session-level setting itself persists.
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SET default_transaction_read_only = on")
        finally:
            cursor.close()
        dbapi_connection.commit()

    return engine


def _verify_session_read_only(connection):
    value = connection.exec_driver_sql("SHOW default_transaction_read_only").scalar()
    if str(value).lower() not in {"on", "true", "1"}:
        raise RuntimeError("PostgreSQL did not enforce a read-only transaction.")


def _rows(session, sql):
    return [dict(row) for row in session.execute(text(sql)).mappings().all()]


def _run_postgresql_inspection(engine, now):
    """Run Q1-Q7 on one held connection, verified read-only.

    The connection is checked out once and held for the verification
    and for every query: returning it to the pool in between would let
    a pooler reset the session setting, so the check and the queries
    must share the same checkout. The transaction the queries run in
    is verified read-only as well (``SHOW transaction_read_only``).
    Before the connection is released, the flag is reset to ``off``
    so read-only cannot leak onto a pooled server session that a
    later read-write client reuses.
    """
    with engine.connect() as connection:
        _verify_session_read_only(connection)
        try:
            with Session(bind=connection) as session:
                value = session.execute(text("SHOW transaction_read_only")).scalar()
                if str(value).lower() not in {"on", "true", "1"}:
                    raise RuntimeError("PostgreSQL did not enforce a read-only transaction.")
                q1 = _rows(session, Q1_QUEUE_BY_STAGE_STATUS)
                q2 = _rows(session, Q2_REFRESH_JOBS_FOR_STORES)
                q3 = _rows(session, Q3_SCHEDULER_ELIGIBILITY)
                q4 = _rows(session, Q4_RUNNING_JOBS)
                # Compare each running job's recorded PID with procfs on this
                # same Fly machine. This distinguishes a live worker from a
                # stale lease without using ps or changing queue state.
                for job in q4:
                    worker_id = str(job.get("worker_id") or "")
                    pid = worker_id.rsplit(":", 1)[-1] if ":" in worker_id else ""
                    proc_cmdline = Path(f"/proc/{pid}/cmdline") if pid.isdigit() else None
                    if proc_cmdline is not None and proc_cmdline.is_file():
                        try:
                            job["worker_process_present"] = True
                            job["worker_process_cmdline"] = proc_cmdline.read_bytes().replace(
                                b"\\x00", b" "
                            ).decode("utf-8", errors="replace").strip()
                        except OSError as exc:
                            job["worker_process_present"] = None
                            job["worker_process_cmdline"] = f"unreadable: {type(exc).__name__}"
                    else:
                        job["worker_process_present"] = False
                        job["worker_process_cmdline"] = None
                q5 = _rows(session, Q5_FAILED_FETCH_JOBS)
                q6 = _rows(session, Q6_QUEUED_FETCH_BY_STORE)
                q7 = _rows(session, Q7_FETCH_CUTOFF_SPLIT)
                q8 = _rows(session, Q8_FAIRNESS_COUNTERS)
        finally:
            # Always reset, even if the inspection itself failed: never
            # leave read-only on a pooled server session.
            try:
                connection.rollback()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
            try:
                connection.exec_driver_sql("SET default_transaction_read_only = off")
            except Exception as exc:  # noqa: BLE001 - report outcome stands
                print(f"WARNING: could not reset read-only flag: {exc}", file=sys.stderr)
    return {
        "generated_at": now.isoformat(),
        "read_only": True,
        "q1_queue_by_stage_status": q1,
        "q2_refresh_jobs_parfumzentrum_sabina": q2,
        "q3_scheduler_eligibility": q3,
        "q4_running_jobs": q4,
        "q5_failed_fetch_jobs": q5,
        "q6_queued_fetch_by_store": q6,
        "q7_fetch_cutoff_split": q7,
        "q8_fairness_counters": q8,
    }


def _fetch_failure_note(report):
    """Summarise the recently failed fetch jobs (Q5) and the queued fetch head (Q6/Q7).

    Groups the failed jobs by the first line of their recorded error,
    so a shared cause (dead product page, store no longer active,
    repeated connector failure) shows up as one signature with a
    count instead of twenty separate rows.
    """
    q5 = report.get("q5_failed_fetch_jobs", []) or []
    q6 = report.get("q6_queued_fetch_by_store", []) or []
    q7 = report.get("q7_fetch_cutoff_split", []) or []
    if not q5 and not q6:
        return "FETCH: no failed fetch jobs and no queued fetch jobs seen."
    signatures = {}
    for job in q5:
        first = (str(job.get("last_error") or "").strip().splitlines() or ["<no error recorded>"])[0][:160]
        signatures[first] = signatures.get(first, 0) + 1
    if signatures:
        sig_text = "; ".join(
            "{count}x {sig}".format(count=count, sig=sig)
            for sig, count in sorted(signatures.items(), key=lambda kv: -kv[1])
        )
    else:
        sig_text = "none"
    cutoff = q7[0] if q7 else {}
    pre = cutoff.get("queued_pre_cutoff", "?")
    post = cutoff.get("queued_post_cutoff", "?")
    head = ", ".join(
        "{slug}: {n} queued, oldest {oldest}".format(
            slug=row.get("store_slug"), n=row.get("queued_jobs"),
            oldest=row.get("oldest_created_at"),
        )
        for row in q6
    ) or "none"
    return (
        "FETCH: {n} recently failed fetch job(s), errors: {sig}. "
        "Queued fetch split by cutoff 2026-11-23T08:27:00Z: {pre} "
        "pre-cutoff (never claimable), {post} post-cutoff. "
        "Queued fetch head by store: {head}."
    ).format(n=len(q5), sig=sig_text, pre=pre, post=post, head=head)


def _interpret(report):
    """One-line interpretation per hypothesis, from the queries."""
    q2 = report["q2_refresh_jobs_parfumzentrum_sabina"]
    q3 = {row["slug"]: row for row in report["q3_scheduler_eligibility"]}
    q4 = report["q4_running_jobs"]
    fetch_note = _fetch_failure_note(report)
    queued_or_running = [job for job in q2 if job["status"] in ("queued", "running")]
    null_external = sum(row["null_external_id"] for row in q3.values())
    eligible = sum(row["eligible_offers"] for row in q3.values())
    if queued_or_running:
        oldest = min(job["created_at"] for job in queued_or_running)
        base = (
            "H1 LIKELY: {n} refresh job(s) for parfumzentrum-de/sabina-es "
            "already queued/running, oldest created {oldest}; the refresh "
            "workflow counts only jobs created in the last hour, so it "
            "saw 0. Next: find why the worker is not consuming them "
            "(discover backlog? stuck handler? see Q1/Q4)."
        ).format(n=len(queued_or_running), oldest=oldest)
        return base + " " + fetch_note
    if eligible and null_external == eligible:
        base = (
            "H2 LIKELY: all {n} eligible offers have external_product_id "
            "NULL, so the scheduler SELECT returns 0 rows. Next: find why "
            "those offers lack an external id, and let the scheduler fall "
            "back to the offer URL (as handle_legacy_refresh already does)."
        ).format(n=eligible)
        return base + " " + fetch_note
    if not q2 and eligible:
        base = (
            "H3 LIKELY: no refresh jobs exist and {n} offers are eligible, "
            "so the scheduler is raising (its except swallows the error) "
            "or the queueing path never ran. Next: read the app machine "
            "logs for the scheduler traceback."
        ).format(n=eligible)
        return base + " " + fetch_note
    if not eligible:
        base = (
            "NO ELIGIBLE OFFERS: Q3 finds 0 active offers for the three "
            "stores, contradicting diagnosis run #2 (57 active). Next: "
            "re-check store slugs/status and the offers table state."
        )
        return base + " " + fetch_note
    base = (
        "MIXED: {n} refresh job(s) exist but none queued/running, "
        "{null_external} of {eligible} eligible offers lack an external "
        "id; running jobs now: {running}. Next: check failed-job errors "
        "in Q2 (last_error) and the worker logs."
    ).format(
        n=len(q2),
        null_external=null_external,
        eligible=eligible,
        running=len(q4),
    )
    return base + " " + fetch_note


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    now = datetime.now(timezone.utc)
    engine = _read_only_engine()
    try:
        report = _run_postgresql_inspection(engine, now)
        print(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default))
        print(f"SUMMARY interpretation: {_interpret(report)}", file=sys.stderr)
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
