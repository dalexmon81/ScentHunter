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

This script runs only the four SELECTs that distinguish them:

- Q1: queue depth by stage/status.
- Q2: refresh jobs for parfumzentrum-de / sabina-es, any age.
- Q3: scheduler eligibility per store (mirrors
  ``_schedule_active_offer_refresh`` in
  ``backend/app/workers/postgres_worker.py``).
- Q4: jobs currently running (what the worker is doing now).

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
       j.payload->>'external_product_id' AS external_product_id,
       left(j.last_error, 200) AS last_error
FROM ingestion_queue_jobs j
JOIN stores s ON s.id = (j.payload->>'store_id')::uuid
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
SELECT id, stage, created_at, started_at, worker_id, attempts,
       left(last_error, 200) AS last_error
FROM ingestion_queue_jobs
WHERE status = 'running'
ORDER BY started_at
LIMIT 5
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
    """Run Q1-Q4 on one held connection, verified read-only.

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
    }


def _interpret(report):
    """One-line interpretation per hypothesis, from the four queries."""
    q2 = report["q2_refresh_jobs_parfumzentrum_sabina"]
    q3 = {row["slug"]: row for row in report["q3_scheduler_eligibility"]}
    q4 = report["q4_running_jobs"]
    queued_or_running = [job for job in q2 if job["status"] in ("queued", "running")]
    null_external = sum(row["null_external_id"] for row in q3.values())
    eligible = sum(row["eligible_offers"] for row in q3.values())
    if queued_or_running:
        oldest = min(job["created_at"] for job in queued_or_running)
        return (
            "H1 LIKELY: {n} refresh job(s) for parfumzentrum-de/sabina-es "
            "already queued/running, oldest created {oldest}; the refresh "
            "workflow counts only jobs created in the last hour, so it "
            "saw 0. Next: find why the worker is not consuming them "
            "(discover backlog? stuck handler? see Q1/Q4)."
        ).format(n=len(queued_or_running), oldest=oldest)
    if eligible and null_external == eligible:
        return (
            "H2 LIKELY: all {n} eligible offers have external_product_id "
            "NULL, so the scheduler SELECT returns 0 rows. Next: find why "
            "those offers lack an external id, and let the scheduler fall "
            "back to the offer URL (as handle_legacy_refresh already does)."
        ).format(n=eligible)
    if not q2 and eligible:
        return (
            "H3 LIKELY: no refresh jobs exist and {n} offers are eligible, "
            "so the scheduler is raising (its except swallows the error) "
            "or the queueing path never ran. Next: read the app machine "
            "logs for the scheduler traceback."
        ).format(n=eligible)
    if not eligible:
        return (
            "NO ELIGIBLE OFFERS: Q3 finds 0 active offers for the three "
            "stores, contradicting diagnosis run #2 (57 active). Next: "
            "re-check store slugs/status and the offers table state."
        )
    return (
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
