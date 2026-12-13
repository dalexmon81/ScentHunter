"""Read-only diagnosis of why active ScentHunter offers are not publishable.

This command only reads. It opens the catalog database through a
PostgreSQL connection that the server itself enforces as read-only
and then issues SELECT statements only. It never writes to the
database, never starts an ingestion, and never calls any seed,
promotion or feed-download helper.

Read-only is enforced in two layers (see ``_read_only_engine``):
a libpq ``options`` startup parameter, plus a ``SET`` statement
executed on every new connection. The startup parameter alone proved
unreliable on the production path: connection poolers/proxies between
the app and Postgres silently discard the ``options`` parameter, so the
setting never reaches the server and the fail-closed check refuses
to run (diagnosis workflow run #1, 2026-12-09).

It mirrors, gate by gate, the publishability rules in
``backend/app/search/catalog.py`` (``_eligible_offer_rows``), reusing the
URL validator and the Notino source-timestamp parser from that module so
the diagnosis cannot drift from the search path. The existing
``backend/scripts/ingestion_coverage_report.py`` only reports per-store
fresh/stale counts; it does not say which gate fails for which offer,
so this script adds the per-offer breakdown.

Run it on the Fly app machine, where the catalog URL is configured::

    cd /app/backend
    PYTHONPATH=/app/backend PYTHONDONTWRITEBYTECODE=1 \\
        /app/.venv/bin/python /tmp/diagnose_offer_freshness.py

The JSON report goes to stdout; a short human summary goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import create_engine, event, func, make_url, or_, select, text
from sqlalchemy.orm import Session

from app.db import database_url
from app.models import (
    Brand,
    Fragrance,
    IngestionRaw,
    LegacyVariantIdMap,
    MatchAudit,
    Offer,
    ProductVariant,
    ProductVariantGtin,
    Store,
)
from app.search.catalog import (
    _eligible_offer_rows,
    _notino_source_timestamp,
    _offer_url_valid,
)

# Canonical gate names, in the same order the search path applies them.
GATE_STORE_ACTIVE = "store_active"
GATE_RAW_PRESENT = "raw_present"
GATE_RAW_PROMOTED = "raw_promoted"
GATE_RAW_VARIANT_MATCHES = "raw_variant_matches"
GATE_AVAILABILITY_SUPPORTED = "availability_supported"
GATE_PRICE_POSITIVE_EUR = "price_positive_eur"
GATE_CAPTURED_FRESH_24H = "captured_fresh_24h"
GATE_VALID_UNTIL_OK = "valid_until_ok"
GATE_MATCH_AUDIT_PRESENT = "match_audit_present"
GATE_CURRENCY_EXPLICIT = "currency_explicit"
GATE_URL_VALID = "url_valid"
GATE_NOTINO_SOURCE_FRESH_12H = "notino_source_fresh_12h"
GATE_DUPLICATE_STORE_VARIANT = "duplicate_store_variant_offer"

GATES = (
    GATE_STORE_ACTIVE,
    GATE_RAW_PRESENT,
    GATE_RAW_PROMOTED,
    GATE_RAW_VARIANT_MATCHES,
    GATE_AVAILABILITY_SUPPORTED,
    GATE_PRICE_POSITIVE_EUR,
    GATE_CAPTURED_FRESH_24H,
    GATE_VALID_UNTIL_OK,
    GATE_MATCH_AUDIT_PRESENT,
    GATE_CURRENCY_EXPLICIT,
    GATE_URL_VALID,
    GATE_NOTINO_SOURCE_FRESH_12H,
    GATE_DUPLICATE_STORE_VARIANT,
)

# Retailers whose coverage holes must surface on their own (owner rule
# 2026-12-11: every existing format, for every fixed retailer). Deloox is
# excluded until Passo 4 (JS challenge, never bypass); Notino is gated on
# API.SH terms; Bplatz is quarantined.
COVERAGE_STORE_SLUGS = ("sabina-es", "parfumzentrum-de", "easycosmetic-de")

LIQUID_BRUN_GTIN = "6291108730001"
LIQUID_BRUN_LEGACY_VARIANT_ID = "VAR-f87146c82d167f4c"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _age_hours(now: datetime, value: datetime | None) -> float | None:
    if value is None:
        return None
    return round((now - _utc(value)).total_seconds() / 3600, 2)


def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return _utc(value).isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def _read_only_engine():
    """Build the catalog engine with server-side read-only enforcement.

    PostgreSQL: read-only is enforced in two layers, because layer 1
    alone proved unreliable on the production path. Diagnosis workflow
    run #1 (2026-12-09) failed with "PostgreSQL did not enforce a
    read-only transaction": the connection succeeded but ``SHOW
    default_transaction_read_only`` returned ``off``.

    1. The ``options`` URL parameter asks libpq to set
       ``default_transaction_read_only`` at connect time. Connection
       poolers/proxies between the app and Postgres silently discard the
       ``options`` startup parameter (the connection succeeds, but the
       value is not in effect), so on the production path the setting
       never reaches the server.
    2. A ``connect`` event runs ``SET default_transaction_read_only =
       on`` as a plain SQL statement on every new DBAPI connection. A
       statement executed after connect reaches the server through any
       pooler, because it is ordinary traffic, not a startup parameter.

    The setting is verified on the very connection that will run the
    queries (see ``_run_postgresql_diagnosis``). Checking a throwaway
    connection would prove nothing: a pooler may reset session state
    when a connection is released, so the check and the queries must
    share one checkout. If verification fails the run aborts before
    any query (fail-closed). The script deliberately does not use the
    shared engine factory, whose engines are read-write: read-only
    must be explicit here.

    SQLite (local isolated tools only): the file is opened through a
    ``mode=ro`` URI, so the database file itself cannot be written either.
    """
    url = make_url(database_url())
    if url.get_backend_name() == "postgresql":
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
    if url.get_backend_name() == "sqlite":
        if url.database and url.database != ":memory:":
            ro_url = make_url(f"sqlite:///file:{url.database}?mode=ro&uri=true")
            return create_engine(ro_url, pool_pre_ping=True)
        return create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False})
    raise RuntimeError(f"Unsupported catalog database dialect: {url.get_backend_name()}.")


def _evaluate_offer(offer, store, raw, variant_row, audit_present, now):
    """Return (failed_gates, detail) for one active offer, gate by gate."""
    failed = []
    detail = {}

    if store.status != "active":
        failed.append(GATE_STORE_ACTIVE)
    detail["store_status"] = store.status
    detail["store_quarantined"] = store.quarantined_at is not None

    if raw is None:
        failed.append(GATE_RAW_PRESENT)
        detail["raw_status"] = None
        detail["raw_variant_matches"] = None
        detail["currency_explicit"] = None
    else:
        detail["raw_status"] = raw.status
        if raw.status != "promoted":
            failed.append(GATE_RAW_PROMOTED)
        matches = (
            raw.product_variant_id == offer.product_variant_id
            and raw.store_id == offer.store_id
        )
        detail["raw_variant_matches"] = matches
        if not matches:
            failed.append(GATE_RAW_VARIANT_MATCHES)
        payload = raw.raw_payload if isinstance(raw.raw_payload, dict) else {}
        explicit = payload.get("currency_explicit")
        detail["currency_explicit"] = explicit
        if explicit is not True:
            failed.append(GATE_CURRENCY_EXPLICIT)

    if offer.availability not in ("in_stock", "out_of_stock"):
        failed.append(GATE_AVAILABILITY_SUPPORTED)

    if not (offer.price is not None and offer.price > 0 and offer.currency == "EUR"):
        failed.append(GATE_PRICE_POSITIVE_EUR)

    captured = _utc(offer.captured_at)
    if captured is None or captured < now - timedelta(hours=24) or captured > now:
        failed.append(GATE_CAPTURED_FRESH_24H)

    valid_until = _utc(offer.valid_until)
    if valid_until is not None and valid_until <= now:
        failed.append(GATE_VALID_UNTIL_OK)

    detail["match_audit_present"] = audit_present
    if not audit_present:
        failed.append(GATE_MATCH_AUDIT_PRESENT)

    url_ok = _offer_url_valid(offer.url, store.domain)
    detail["url_valid"] = url_ok
    if not url_ok:
        failed.append(GATE_URL_VALID)

    if store.slug == "notino-fr":
        source_time = _notino_source_timestamp(raw) if raw is not None else None
        detail["notino_source_updated_at"] = source_time
        detail["notino_source_age_hours"] = _age_hours(now, source_time)
        if (
            source_time is None
            or source_time > now + timedelta(minutes=5)
            or source_time < now - timedelta(hours=12)
        ):
            failed.append(GATE_NOTINO_SOURCE_FRESH_12H)
    else:
        detail["notino_source_updated_at"] = None
        detail["notino_source_age_hours"] = None

    return failed, detail


def _offer_row(offer, store, raw, variant_row, failed, detail, now):
    fragrance_name = variant_row[1] if variant_row else None
    brand_name = variant_row[2] if variant_row else None
    size_ml = variant_row[3] if variant_row else None
    concentration = variant_row[4] if variant_row else None
    return {
        "offer_id": str(offer.id),
        "store": store.slug,
        "store_name": store.name,
        "product_variant_id": str(offer.product_variant_id) if offer.product_variant_id else None,
        "fragrance": fragrance_name,
        "brand": brand_name,
        "size_ml": size_ml,
        "concentration": concentration,
        "price": str(offer.price),
        "currency": offer.currency,
        "availability": offer.availability,
        "captured_at": _utc(offer.captured_at).isoformat() if offer.captured_at else None,
        "age_hours": _age_hours(now, offer.captured_at),
        "valid_until": _utc(offer.valid_until).isoformat() if offer.valid_until else None,
        "ingestion_raw_id": str(offer.ingestion_raw_id) if offer.ingestion_raw_id else None,
        "failed_gates": failed,
        "publishable": not failed,
        **detail,
    }


def _resolve_liquid_brun(session):
    """Resolve Liquid Brun variant ids via legacy id, GTIN column and GTIN table."""
    found = {"legacy_variant_id": [], "variant_gtin_column": [], "variant_gtin_table": []}
    legacy = session.scalars(
        select(LegacyVariantIdMap.product_variant_id).where(
            LegacyVariantIdMap.legacy_variant_id == LIQUID_BRUN_LEGACY_VARIANT_ID
        )
    ).all()
    found["legacy_variant_id"] = [str(v) for v in legacy]
    by_column = session.scalars(
        select(ProductVariant.id).where(ProductVariant.gtin == LIQUID_BRUN_GTIN)
    ).all()
    found["variant_gtin_column"] = [str(v) for v in by_column]
    by_table = session.scalars(
        select(ProductVariantGtin.product_variant_id).where(
            or_(
                ProductVariantGtin.normalized_gtin == LIQUID_BRUN_GTIN,
                ProductVariantGtin.gtin == LIQUID_BRUN_GTIN,
            )
        )
    ).all()
    found["variant_gtin_table"] = [str(v) for v in by_table]
    union = sorted({v for values in found.values() for v in values})
    return found, union


def _resolve_hawas_kobra(session):
    """Resolve Hawas Kobra variant ids by fragrance name (brand Rasasi)."""
    rows = session.execute(
        select(ProductVariant.id, Fragrance.name, Brand.name)
        .join(Fragrance, ProductVariant.fragrance_id == Fragrance.id)
        .join(Brand, Fragrance.brand_id == Brand.id)
        .where(
            func.lower(Fragrance.name).contains("hawas", autoescape=True),
            func.lower(Fragrance.name).contains("kobra", autoescape=True),
        )
        .order_by(Brand.name, Fragrance.name, ProductVariant.size_ml)
    ).all()
    return rows


def _spot_check(variant_ids, offer_rows):
    rows = [row for row in offer_rows if row["product_variant_id"] in variant_ids]
    by_store = Counter(row["store"] for row in rows)
    return {
        "variant_ids": sorted(variant_ids),
        "variant_count": len(variant_ids),
        "active_offers": len(rows),
        "publishable": sum(1 for row in rows if row["publishable"]),
        "not_publishable": sum(1 for row in rows if not row["publishable"]),
        "by_store": dict(sorted(by_store.items())),
        "by_gate": {
            gate: sum(1 for row in rows if gate in row["failed_gates"])
            for gate in GATES
            if any(gate in row["failed_gates"] for row in rows)
        },
        "offers": rows,
    }


def _verify_session_read_only(connection):
    """Fail closed unless the server reports read-only for this session."""
    value = connection.exec_driver_sql("SHOW default_transaction_read_only").scalar()
    if str(value).lower() not in {"on", "true", "1"}:
        raise RuntimeError("PostgreSQL did not enforce a read-only transaction.")


def _run_postgresql_diagnosis(engine, now):
    """Run the diagnosis on one held connection, verified read-only.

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
                report = build_report(session, now)
        finally:
            # Always reset, even if the diagnosis itself failed: never
            # leave read-only on a pooled server session.
            try:
                connection.rollback()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
            try:
                connection.exec_driver_sql("SET default_transaction_read_only = off")
            except Exception as exc:  # noqa: BLE001 - report outcome stands
                print(f"WARNING: could not reset read-only flag: {exc}", file=sys.stderr)
        return report


def _coverage_matrix(session, eligible):
    """Catalog variants x fixed retailers: publishable offers per cell.

    The freshness sections above only examine offers that already exist,
    so a variant with no offer anywhere was invisible and format holes
    were found by hand on the site. This matrix lists every catalog
    variant, counts publishable offers per fixed retailer, and names
    both the variants at zero everywhere and the per-retailer holes
    where another fixed retailer already proves the format exists.
    """
    publishable_by_cell = Counter()
    for offer, store, _raw in eligible:
        if store.slug in COVERAGE_STORE_SLUGS and offer.product_variant_id:
            publishable_by_cell[(offer.product_variant_id, store.slug)] += 1

    variants = []
    zero_variants = []
    holes = []
    for variant, fragrance, brand in session.execute(
        select(ProductVariant, Fragrance, Brand)
        .join(Fragrance, ProductVariant.fragrance_id == Fragrance.id)
        .join(Brand, Fragrance.brand_id == Brand.id)
        .order_by(Brand.name, Fragrance.name, ProductVariant.concentration,
                  ProductVariant.size_ml, ProductVariant.id)
    ).all():
        cells = {
            slug: publishable_by_cell.get((variant.id, slug), 0)
            for slug in COVERAGE_STORE_SLUGS
        }
        row = {
            "product_variant_id": str(variant.id),
            "brand": brand.name,
            "fragrance": fragrance.name,
            "concentration": variant.concentration,
            "size_ml": variant.size_ml,
            "is_tester": variant.is_tester,
            "is_refill": variant.is_refill,
            "is_gift_set": variant.is_gift_set,
            "is_mini": variant.is_mini,
            "publishable_by_store": cells,
            "publishable_total": sum(cells.values()),
        }
        variants.append(row)
        if row["publishable_total"] == 0:
            zero_variants.append(row)
        elif any(count == 0 for count in cells.values()):
            holes.append(row)

    return {
        "stores": list(COVERAGE_STORE_SLUGS),
        "variant_count": len(variants),
        "variants_with_publishable_offer": len(variants) - len(zero_variants),
        "variants_at_zero": len(zero_variants),
        "retailer_holes": len(holes),
        "hole_cells": sum(
            1 for row in holes
            for count in row["publishable_by_store"].values() if count == 0
        ),
        "zero_variants": zero_variants,
        "holes": holes,
        "variants": variants,
    }


def build_report(session, now):
    # One SELECT for every active offer with its store and raw row; the raw
    # join is outer because an offer without a raw row must still be reported.
    rows = session.execute(
        select(Offer, Store, IngestionRaw)
        .join(Store, Offer.store_id == Store.id)
        .outerjoin(IngestionRaw, Offer.ingestion_raw_id == IngestionRaw.id)
        .where(Offer.status == "active")
        .order_by(Store.slug, Offer.captured_at, Offer.id)
    ).all()

    offer_ids = [offer.id for offer, _, _ in rows]
    audit_pairs = set()
    if offer_ids:
        audit_pairs = {
            (offer_id, variant_id)
            for offer_id, variant_id in session.execute(
                select(MatchAudit.offer_id, MatchAudit.product_variant_id).where(
                    MatchAudit.offer_id.in_(offer_ids)
                )
            ).all()
        }

    variant_ids = {offer.product_variant_id for offer, _, _ in rows if offer.product_variant_id}
    variant_rows = {}
    if variant_ids:
        for variant, fragrance, brand in session.execute(
            select(ProductVariant, Fragrance, Brand)
            .join(Fragrance, ProductVariant.fragrance_id == Fragrance.id)
            .join(Brand, Fragrance.brand_id == Brand.id)
            .where(ProductVariant.id.in_(variant_ids))
        ).all():
            variant_rows[variant.id] = (
                variant,
                fragrance.name,
                brand.name,
                variant.size_ml,
                variant.concentration,
            )

    # The public search path deduplicates mirrors to one offer per store/variant.
    # Use its returned IDs so this report counts the same rows the API can publish.
    eligible = _eligible_offer_rows(session, now)
    eligible_ids = {str(offer.id) for offer, _store, _raw in eligible}

    offer_rows = []
    by_store = {}
    by_gate = Counter()
    for offer, store, raw in rows:
        audit_present = (offer.id, offer.product_variant_id) in audit_pairs
        failed, detail = _evaluate_offer(
            offer, store, raw, variant_rows.get(offer.product_variant_id), audit_present, now
        )
        if not failed and str(offer.id) not in eligible_ids:
            failed.append(GATE_DUPLICATE_STORE_VARIANT)
        row = _offer_row(
            offer, store, raw, variant_rows.get(offer.product_variant_id), failed, detail, now
        )
        offer_rows.append(row)
        store_stats = by_store.setdefault(
            store.slug, {"active": 0, "publishable": 0, "not_publishable": 0, "by_gate": Counter()}
        )
        store_stats["active"] += 1
        if failed:
            store_stats["not_publishable"] += 1
        else:
            store_stats["publishable"] += 1
        for gate in failed:
            by_gate[gate] += 1
            store_stats["by_gate"][gate] += 1

    # Cross-check against the search path itself: the publishable count must
    # equal the number of rows _eligible_offer_rows returns right now.
    publishable = sum(1 for row in offer_rows if row["publishable"])

    liquid_found, liquid_ids = _resolve_liquid_brun(session)
    hawas_rows = _resolve_hawas_kobra(session)
    hawas_ids = [str(variant_id) for variant_id, _, _ in hawas_rows]

    return {
        "generated_at": now.isoformat(),
        "read_only": True,
        "gates": list(GATES),
        "totals": {
            "active_offers": len(offer_rows),
            "publishable": publishable,
            "not_publishable": len(offer_rows) - publishable,
            "cross_check_eligible_offer_rows": len(eligible),
            "cross_check_matches": len(eligible) == publishable,
        },
        "by_gate": {gate: by_gate[gate] for gate in GATES if by_gate[gate]},
        "by_store": {
            slug: {
                "active": stats["active"],
                "publishable": stats["publishable"],
                "not_publishable": stats["not_publishable"],
                "by_gate": dict(sorted(stats["by_gate"].items())),
            }
            for slug, stats in sorted(by_store.items())
        },
        "spot_checks": {
            "liquid_brun": {
                "gtin": LIQUID_BRUN_GTIN,
                "legacy_variant_id": LIQUID_BRUN_LEGACY_VARIANT_ID,
                "resolved_by": liquid_found,
                **_spot_check(set(liquid_ids), offer_rows),
            },
            "hawas_kobra": {
                "variants": [
                    {
                        "product_variant_id": str(variant_id),
                        "fragrance": fragrance_name,
                        "brand": brand_name,
                    }
                    for variant_id, fragrance_name, brand_name in hawas_rows
                ],
                **_spot_check(set(hawas_ids), offer_rows),
            },
        },
        "coverage": _coverage_matrix(session, eligible),
        "offers": offer_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    now = datetime.now(timezone.utc)
    engine = _read_only_engine()
    try:
        if engine.dialect.name == "postgresql":
            report = _run_postgresql_diagnosis(engine, now)
        else:
            with Session(engine) as session:
                report = build_report(session, now)
        print(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default))
        not_publishable = report["totals"]["not_publishable"]
        top_gates = sorted(report["by_gate"].items(), key=lambda item: -item[1])[:5]
        print(
            "SUMMARY active={active} publishable={publishable} "
            "not_publishable={not_publishable} cross_check_matches={cross_check}".format(
                active=report["totals"]["active_offers"],
                publishable=report["totals"]["publishable"],
                not_publishable=not_publishable,
                cross_check=report["totals"]["cross_check_matches"],
            ),
            file=sys.stderr,
        )
        print(
            "SUMMARY top failing gates: "
            + ", ".join(f"{gate}={count}" for gate, count in top_gates),
            file=sys.stderr,
        )
        coverage = report["coverage"]
        print(
            "SUMMARY coverage stores={stores} variants={variants} "
            "with_publishable={with_pub} at_zero={zero} "
            "retailer_holes={holes} hole_cells={cells}".format(
                stores=",".join(coverage["stores"]),
                variants=coverage["variant_count"],
                with_pub=coverage["variants_with_publishable_offer"],
                zero=coverage["variants_at_zero"],
                holes=coverage["retailer_holes"],
                cells=coverage["hole_cells"],
            ),
            file=sys.stderr,
        )
        print(
            "SUMMARY spot checks: liquid_brun active={} publishable={}; "
            "hawas_kobra variants={} active={} publishable={}".format(
                report["spot_checks"]["liquid_brun"]["active_offers"],
                report["spot_checks"]["liquid_brun"]["publishable"],
                report["spot_checks"]["hawas_kobra"]["variant_count"],
                report["spot_checks"]["hawas_kobra"]["active_offers"],
                report["spot_checks"]["hawas_kobra"]["publishable"],
            ),
            file=sys.stderr,
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
