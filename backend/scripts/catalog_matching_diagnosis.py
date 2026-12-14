"""Read-only report for staged catalog matching and automation ledger state."""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

def _payload_text(payload, *keys):
    if not isinstance(payload, dict):
        return None
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def aggregate_matching_report(
    staged_pending: list[dict],
    latest_diagnosis: dict | None,
    latest_cycle: dict | None,
    *,
    examples_per_group: int = 3,
    example_limits: dict[tuple[str, str], int] | None = None,
) -> dict:
    """Aggregate staged rows and retain the latest ledger evidence, without I/O."""
    examples_per_group = max(0, int(examples_per_group))
    by_store_reason: dict[tuple[str, str], list[dict]] = defaultdict(list)
    counts = Counter(
        (str(row.get("store") or "?"), str(row.get("reason") or "unknown"))
        for row in staged_pending
    )
    for row in staged_pending:
        store = str(row.get("store") or "?")
        reason = str(row.get("reason") or "unknown")
        group = by_store_reason[(store, reason)]
        limit = (example_limits or {}).get(
            (store, reason), examples_per_group,
        )
        if len(group) < max(0, int(limit)):
            group.append({
                "title": row.get("title"),
                "url": row.get("url"),
                "external_product_id": row.get("external_product_id"),
                "updated_at": row.get("updated_at"),
            })

    groups = [
        {
            "retailer": store,
            "reason": reason,
            "count": counts[(store, reason)],
            "examples": by_store_reason[(store, reason)],
        }
        for store, reason in sorted(counts)
    ]

    by_retailer = {}
    by_reason = Counter()
    for (store, reason), count in sorted(counts.items()):
        by_retailer.setdefault(store, {"total": 0, "by_reason": {}})
        by_retailer[store]["total"] += count
        by_retailer[store]["by_reason"][reason] = count
        by_reason[reason] += count

    latest_diagnosis = latest_diagnosis or {}
    latest_cycle = latest_cycle or {}
    return {
        "read_only": True,
        "staged_pending_total": len(staged_pending),
        "staged_by_retailer": by_retailer,
        "staged_by_reason": dict(by_reason.most_common()),
        "staged_groups": sorted(
            groups, key=lambda group: (-group["count"], group["retailer"],
                                       group["reason"])
        ),
        "latest_ledger": {
            "diagnosis_created_at": latest_diagnosis.get("created_at"),
            "pending_by_reason": (
                latest_diagnosis.get("detail", {}).get("pending_by_reason") or {}
                if isinstance(latest_diagnosis.get("detail"), dict) else {}
            ),
            "cycle_created_at": latest_cycle.get("created_at"),
            "shopify_by_retailer": (
                latest_cycle.get("detail", {}).get("shopify") or {}
                if isinstance(latest_cycle.get("detail"), dict) else {}
            ),
        },
    }


def _read_only_engine():
    from sqlalchemy import create_engine, event
    from sqlalchemy.engine import make_url

    from app.db import database_url

    url = make_url(database_url())
    if url.get_backend_name() == "postgresql":
        url = url.update_query_dict({
            "options": "-c default_transaction_read_only=on",
        })
        engine = create_engine(
            url, pool_pre_ping=True, pool_size=1, max_overflow=0,
            pool_recycle=1800,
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
    if url.get_backend_name() == "sqlite":
        if url.database and url.database != ":memory:":
            url = make_url(
                f"sqlite:///file:{url.database}?mode=ro&uri=true"
            )
        engine = create_engine(url, pool_pre_ping=True)

        @event.listens_for(engine, "connect")
        def _enforce_sqlite_read_only(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA query_only = ON")
            finally:
                cursor.close()

        return engine
    raise RuntimeError(
        f"Unsupported catalog database dialect: {url.get_backend_name()}."
    )


def _json_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value if isinstance(value, dict) else {}


def _latest_ledger_row(session, kind):
    from sqlalchemy import text

    row = session.execute(
        text(
            "SELECT detail, created_at FROM automation_ledger "
            "WHERE kind = :kind ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"kind": kind},
    ).first()
    if row is None:
        return {}
    return {
        "detail": _json_value(row.detail),
        "created_at": row.created_at.isoformat()
        if row.created_at else None,
    }


def _run_read_only(engine):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            session_setting = connection.exec_driver_sql(
                "SHOW default_transaction_read_only"
            ).scalar()
            transaction_setting = connection.exec_driver_sql(
                "SHOW transaction_read_only"
            ).scalar()
            if str(session_setting).lower() not in {"on", "true", "1"} \
                    or str(transaction_setting).lower() not in {"on", "true", "1"}:
                raise RuntimeError(
                    "PostgreSQL did not enforce a read-only transaction."
                )
        elif connection.dialect.name == "sqlite":
            query_only = connection.exec_driver_sql(
                "PRAGMA query_only"
            ).scalar()
            if query_only != 1:
                raise RuntimeError("SQLite did not enforce query-only mode.")
        try:
            with Session(bind=connection) as session:
                rows = session.execute(text(
                    "SELECT s.slug AS store, r.rejection_reason AS reason, "
                    "r.raw_payload AS payload, r.external_product_id AS external_id, "
                    "r.updated_at AS updated_at "
                    "FROM ingestion_raw r JOIN stores s ON s.id = r.store_id "
                    "WHERE r.status = 'pending' "
                    "ORDER BY s.slug, r.updated_at DESC, r.id"
                )).all()
                staged = []
                for row in rows:
                    payload = _json_value(row.payload)
                    staged.append({
                        "store": row.store,
                        "reason": row.reason,
                        "title": _payload_text(
                            payload, "title", "raw_name", "name",
                            "product_name", "productName",
                        ),
                        "url": _payload_text(
                            payload, "product_url", "productUrl", "url",
                            "link", "canonical_url",
                        ),
                        "external_product_id": row.external_id,
                        "updated_at": row.updated_at.isoformat()
                        if row.updated_at else None,
                    })
                diagnosis = _latest_ledger_row(session, "diagnosis")
                cycle = _latest_ledger_row(session, "cycle")
                return aggregate_matching_report(
                    staged, diagnosis, cycle,
                    example_limits={
                        ("perfumemarket", "canonical_product_has_no_declared_variants"): 9,
                    },
                )
        finally:
            if connection.dialect.name == "postgresql":
                try:
                    connection.rollback()
                    connection.exec_driver_sql(
                        "SET default_transaction_read_only = off"
                    )
                except Exception as exc:
                    print(
                        f"WARNING: could not reset read-only flag: {exc}",
                        file=sys.stderr,
                    )


def _json_default(value):
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Write the JSON report to this path.")
    args = parser.parse_args()

    engine = _read_only_engine()
    try:
        report = _run_read_only(engine)
        report["generated_at"] = datetime.now(timezone.utc).isoformat()
        rendered = json.dumps(
            report, ensure_ascii=False, indent=2, default=_json_default,
        )
        if args.out:
            output = Path(args.out)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered + "\n", encoding="utf-8")
        print(rendered)
        top = list(report["staged_by_reason"].items())[:5]
        print(
            f"SUMMARY pending={report['staged_pending_total']} "
            + " ".join(f"{reason}={count}" for reason, count in top),
            file=sys.stderr,
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
