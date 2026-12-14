"""Read-only operational coverage report for canonical retailer ingestion.

This command reads ingestion_runs and staged raw rows only. It never downloads
retailer data, starts jobs, changes offers, or relaxes publication validation.
Run it inside the pilot container:

    python scripts/ingestion_coverage_report.py --hours 168

The report separates discovery volume, promoted offer volume, unresolved rows,
and the latest per-store run. A store with zero runs is visibly different from
a store that ran but produced no safe matches.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from collections import Counter

from sqlalchemy import create_engine, event, func, make_url, select
from sqlalchemy.orm import Session

from app.db import database_url
from app.models import IngestionRaw, IngestionRun, Offer, Store


def _read_only_engine():
    """Create a PostgreSQL engine whose server-side session is read-only."""
    url = make_url(database_url())
    if url.get_backend_name() != "postgresql":
        raise RuntimeError("Coverage report requires PostgreSQL read-only enforcement.")
    url = url.update_query_dict({"options": "-c default_transaction_read_only=on"})
    engine = create_engine(
        url, pool_pre_ping=True, pool_size=1, max_overflow=0, pool_recycle=1800
    )

    @event.listens_for(engine, "connect")
    def _enforce_session_read_only(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SET default_transaction_read_only = on")
        finally:
            cursor.close()
        dbapi_connection.commit()

    return engine


def _verify_read_only(connection) -> None:
    """Fail closed unless both the session and current transaction are read-only."""
    session_value = connection.exec_driver_sql(
        "SHOW default_transaction_read_only"
    ).scalar()
    transaction_value = connection.exec_driver_sql(
        "SHOW transaction_read_only"
    ).scalar()
    allowed = {"on", "true", "1"}
    if str(session_value).lower() not in allowed:
        raise RuntimeError("PostgreSQL session is not read-only; refusing coverage report.")
    if str(transaction_value).lower() not in allowed:
        raise RuntimeError("PostgreSQL transaction is not read-only; refusing coverage report.")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def build_report(session: Session, *, since: datetime) -> dict:
    now = datetime.now(timezone.utc)
    since = _utc(since) or now
    freshness_cutoff = now - timedelta(hours=24)
    window_hours = max((now - since).total_seconds() / 3600, 1)
    stores = session.scalars(select(Store).order_by(Store.slug)).all()
    rows = []
    for store in stores:
        runs = session.scalars(
            select(IngestionRun)
            .where(IngestionRun.store_id == store.id, IngestionRun.started_at >= since)
            .order_by(IngestionRun.started_at.desc())
        ).all()
        run_totals = {
            "runs": len(runs),
            "completed": sum(run.status == "completed" for run in runs),
            "partial": sum(run.status == "partial" for run in runs),
            "failed": sum(run.status == "failed" for run in runs),
            "products_discovered": sum(run.products_discovered or 0 for run in runs),
            "offers_created": sum(run.offers_created or 0 for run in runs),
            "offers_updated": sum(run.offers_updated or 0 for run in runs),
            "offers_rejected": sum(run.offers_rejected or 0 for run in runs),
        }
        latest = runs[0] if runs else None
        completed = run_totals["completed"]
        failed = run_totals["failed"]
        run_totals["run_success_rate"] = _rate(completed, len(runs))
        run_totals["run_failure_rate"] = _rate(failed, len(runs))
        run_totals["products_discovered_per_hour"] = round(
            run_totals["products_discovered"] / window_hours, 2
        )
        run_totals["offer_events_per_hour"] = round(
            (run_totals["offers_created"] + run_totals["offers_updated"]) / window_hours, 2
        )

        raw_rows = session.execute(
            select(IngestionRaw.status, IngestionRaw.rejection_reason, func.count())
            .where(IngestionRaw.store_id == store.id, IngestionRaw.created_at >= since)
            .group_by(IngestionRaw.status, IngestionRaw.rejection_reason)
        ).all()
        raw_counts = Counter()
        reason_counts = Counter()
        for status, reason, count in raw_rows:
            raw_counts[str(status)] += int(count)
            if reason:
                reason_counts[str(reason)[:120]] += int(count)

        active_offers = session.scalar(
            select(func.count()).select_from(Offer).where(
                Offer.store_id == store.id, Offer.status == "active"
            )
        ) or 0
        fresh_active_offers = session.scalar(
            select(func.count()).select_from(Offer).where(
                Offer.store_id == store.id,
                Offer.status == "active",
                Offer.captured_at >= freshness_cutoff,
                Offer.captured_at <= now,
            )
        ) or 0
        last_sync = _utc(store.last_successful_sync_at)
        latest_started = _utc(latest.started_at) if latest else None
        raw_total = sum(raw_counts.values())

        rows.append({
            "store": store.slug,
            "name": store.name,
            "connector_status": store.status,
            "last_successful_sync_at": (
                store.last_successful_sync_at.isoformat()
                if store.last_successful_sync_at else None
            ),
            "consecutive_failures": store.consecutive_failures,
            "last_successful_sync_age_seconds": (
                max(0, int((now - last_sync).total_seconds())) if last_sync else None
            ),
            "latest_run_age_seconds": (
                max(0, int((now - latest_started).total_seconds())) if latest_started else None
            ),
            "raw_rows_total": raw_total,
            "raw_promoted_rate": _rate(raw_counts.get("promoted", 0), raw_total),
            "active_offers_fresh_24h": int(fresh_active_offers),
            "active_offers_stale_24h": max(0, int(active_offers) - int(fresh_active_offers)),
            "latest_run": ({
                "id": str(latest.id),
                "status": latest.status,
                "started_at": latest.started_at.isoformat() if latest.started_at else None,
                "finished_at": latest.finished_at.isoformat() if latest.finished_at else None,
                # Error text can contain URLs or upstream details; expose only a count.
                "error_count": len(latest.errors or []),
            } if latest else None),
            **run_totals,
            "staged_rows_by_status": dict(sorted(raw_counts.items())),
            "top_unresolved_reasons": [
                {"reason": reason, "count": count}
                for reason, count in reason_counts.most_common(10)
            ],
            "active_offers_in_database": int(active_offers),
            "active_offers_fresh_24h": int(fresh_active_offers),
            "active_offers_stale_24h": max(0, int(active_offers) - int(fresh_active_offers)),
        })

    since_text = since.isoformat()
    return {
        "generated_at": now.isoformat(),
        "window_start": since_text,
        "stores": rows,
        "totals": {
            "stores": len(rows),
            "stores_with_runs": sum(row["runs"] > 0 for row in rows),
            "products_discovered": sum(row["products_discovered"] for row in rows),
            "offers_created": sum(row["offers_created"] for row in rows),
            "offers_updated": sum(row["offers_updated"] for row in rows),
            "offers_rejected": sum(row["offers_rejected"] for row in rows),
            "active_offers_in_database": sum(row["active_offers_in_database"] for row in rows),
            "active_offers_fresh_24h": sum(row["active_offers_fresh_24h"] for row in rows),
            "active_offers_stale_24h": sum(row["active_offers_stale_24h"] for row in rows),
            "run_success_rate": _rate(
                sum(row["completed"] for row in rows), sum(row["runs"] for row in rows)
            ),
            "run_failure_rate": _rate(
                sum(row["failed"] for row in rows), sum(row["runs"] for row in rows)
            ),
            "products_discovered_per_hour": round(
                sum(row["products_discovered"] for row in rows) /
                window_hours, 2
            ),
            "offer_events_per_hour": round(
                sum(row["offers_created"] + row["offers_updated"] for row in rows) /
                max((now - since).total_seconds() / 3600, 1), 2
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=168)
    args = parser.parse_args()
    if isinstance(args.hours, bool) or not 1 <= args.hours <= 24 * 365:
        parser.error("--hours must be between 1 and 8760")
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    engine = _read_only_engine()
    try:
        with engine.connect() as connection:
            _verify_read_only(connection)
            try:
                with Session(bind=connection) as session:
                    report = build_report(session, since=since)
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0
            finally:
                # Do not leak the session-level read-only flag through a pooler.
                connection.rollback()
                connection.exec_driver_sql("SET default_transaction_read_only = off")
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
