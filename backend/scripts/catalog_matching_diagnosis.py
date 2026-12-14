"""Read-only report for staged catalog matching and automation ledger state."""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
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
    stores: list[dict] | None = None,
    latest_shopify_by_retailer: dict | None = None,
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
    stores = stores or []
    diagnosis_detail = latest_diagnosis.get("detail")
    pending = (
        diagnosis_detail.get("pending_by_reason")
        if isinstance(diagnosis_detail, dict) else None
    )
    pending = pending if isinstance(pending, dict) else None
    retailer_pending = defaultdict(dict)
    for key, count in (pending or {}).items():
        if isinstance(key, str):
            retailer, separator, reason = key.partition(":")
            if separator and retailer and reason:
                retailer_pending[retailer][reason] = count
    if latest_shopify_by_retailer is None:
        cycle_detail = latest_cycle.get("detail")
        shopify = (
            cycle_detail.get("shopify")
            if isinstance(cycle_detail, dict) else None
        )
        latest_shopify_by_retailer = {
            retailer: {"created_at": latest_cycle.get("created_at"), "detail": detail}
            for retailer, detail in (shopify or {}).items()
            if isinstance(detail, dict)
        } if isinstance(shopify, dict) else {}
    retailers = (
        {store["slug"] for store in stores}
        | set(by_retailer)
        | set(retailer_pending)
        | set(latest_shopify_by_retailer)
    )
    return {
        "read_only": True,
        "stores": stores,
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
            "by_retailer": {
                retailer: {
                    "diagnosis_created_at": (
                        latest_diagnosis.get("created_at")
                        if pending is not None else None
                    ),
                    "pending_by_reason": retailer_pending.get(retailer, {}),
                    "cycle_created_at": latest_shopify_by_retailer.get(
                        retailer, {}
                    ).get("created_at"),
                    "shopify": latest_shopify_by_retailer.get(
                        retailer, {}
                    ).get("detail"),
                }
                for retailer in sorted(retailers)
            },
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


def _timestamp(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _utc_datetime(value):
    if not value:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except ValueError:
        return None
    return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc))


def shopify_monitor(store, state, latest, *, now):
    """Report known worker restrictions; legacy connector cooldown may differ."""
    state = state if isinstance(state, dict) else {}
    latest = latest if isinstance(latest, dict) else {}
    last_fetch = _utc_datetime(state.get("last_fetch_at"))
    cooldown = _utc_datetime(state.get("cooldown_until"))
    bounds = ([last_fetch + timedelta(hours=20)] if last_fetch else []) + (
        [cooldown] if cooldown else []
    )
    failure = store.get("last_connector_error")
    return {
        "status": store.get("status"),
        "quarantined": store.get("status") == "quarantined" or bool(store.get("quarantined_at")),
        "quarantined_at": store.get("quarantined_at"),
        "last_connector_error": failure,
        "http_429": "429" in str(failure or "") or latest.get("stop_reason") == "http_429",
        "consecutive_failures": store.get("consecutive_failures"),
        "last_successful_sync_at": store.get("last_successful_sync_at"),
        "last_fetch_at": last_fetch.isoformat() if last_fetch else None,
        "cooldown_until": cooldown.isoformat() if cooldown else None,
        "shopify_next_fetch_not_before": max(bounds).isoformat() if bounds else None,
        "shopify_waiting": now < max(bounds) if bounds else None,
        "retry_note": (
            "Shopify state only; unknown legacy connector cooldown is not overridden. "
            "Do not probe while rate limited or quarantined."
        ),
    }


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
        "created_at": _timestamp(row.created_at),
    }


def _latest_cycle_evidence(session):
    """Keep the newest cycle and the newest Shopify entry for each retailer.

    Disabled or partial cycles need not contain an entry for every retailer.
    """
    from sqlalchemy import text

    rows = session.execute(text(
        "SELECT detail, created_at FROM automation_ledger "
        "WHERE kind = :kind ORDER BY created_at DESC, id DESC"
    ).execution_options(stream_results=True), {"kind": "cycle"})
    latest = {}
    by_retailer = {}
    for index, row in enumerate(rows):
        detail = _json_value(row.detail)
        created_at = _timestamp(row.created_at)
        if index == 0:
            latest = {"detail": detail, "created_at": created_at}
        shopify = detail.get("shopify")
        if isinstance(shopify, dict):
            for retailer, evidence in shopify.items():
                if isinstance(evidence, dict):
                    by_retailer.setdefault(retailer, {
                        "created_at": created_at, "detail": evidence,
                    })
    return latest, by_retailer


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
                stores = [
                    {"slug": row.slug, "status": row.status, "country": row.country}
                    for row in session.execute(text(
                        "SELECT slug, status, country FROM stores ORDER BY slug"
                    ))
                ]
                connector_health = {
                    row.slug: {
                        "quarantined_at": _timestamp(row.quarantined_at),
                        "last_connector_error": row.last_connector_error,
                        "consecutive_failures": row.consecutive_failures,
                        "last_successful_sync_at": _timestamp(row.last_successful_sync_at),
                    }
                    for row in session.execute(text(
                        "SELECT slug, quarantined_at, last_connector_error, "
                        "consecutive_failures, last_successful_sync_at FROM stores ORDER BY slug"
                    ))
                }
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
                        "updated_at": _timestamp(row.updated_at),
                    })
                diagnosis = _latest_ledger_row(session, "diagnosis")
                cycle, by_retailer = _latest_cycle_evidence(session)
                report = aggregate_matching_report(
                    staged, diagnosis, cycle,
                    stores=stores,
                    latest_shopify_by_retailer=by_retailer,
                    example_limits={
                        ("perfumemarket", "canonical_product_has_no_declared_variants"): 9,
                    },
                )
                report["connector_health"] = connector_health
                states = {
                    row.key: _json_value(row.value)
                    for row in session.execute(text(
                        "SELECT key, value FROM automation_state "
                        "WHERE key IN ('shopify_orioudh_state', 'shopify_perfumemarket_state')"
                    ))
                }
                now = datetime.now(timezone.utc)
                store_status = {store["slug"]: store["status"] for store in stores}
                report["shopify_monitor"] = {
                    slug: shopify_monitor(
                        {**connector_health.get(slug, {}), "status": store_status.get(slug)},
                        states.get(f"shopify_{slug}_state"),
                        by_retailer.get(slug, {}).get("detail"),
                        now=now,
                    )
                    for slug in ("orioudh", "perfumemarket")
                }
                return report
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
