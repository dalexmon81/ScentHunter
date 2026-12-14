"""Read-only assessment of staged Shopify offers; never fetch or publish."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.matching.canonical_matching import resolve_canonical_variant
from app.models import IngestionRaw, LegacyVariantIdMap, Store
from app.search.catalog import catalog_status
from app.workers.shopify_promote import store_health_reason
from scripts.catalog_matching_diagnosis import _read_only_engine, _run_read_only, _utc_datetime

RETAILERS = ("orioudh", "perfumemarket")
MAX_CAP = 200


def assess_row(session, row, store, tier_a_ids, now):
    """Assess one staged row without treating staging time as fetch proof."""
    reasons = []
    health = store_health_reason(store, store.slug)
    if health:
        if store.status == "quarantined" or store.quarantined_at:
            reasons.append("quarantined")
        if store.slug == "perfumemarket" and "429" in str(store.last_connector_error or ""):
            reasons.append("http_429")
        if not reasons:
            reasons.append(health)
    created = _utc_datetime(row.created_at)
    if created is None or not timedelta(0) <= now - created < timedelta(hours=24):
        reasons.append("staged_stale_or_future")
    payload = row.raw_payload if isinstance(row.raw_payload, dict) else {}
    result = resolve_canonical_variant(
        session, store_id=store.id, external_product_id=row.external_product_id,
        record=payload,
    )
    if result.match is None:
        reasons.append(result.reason)
        match = None
    elif result.match.product_variant_id not in tier_a_ids:
        reasons.append("not_tier_a_seed_variant")
        match = result.match.method
    elif result.match.method not in ("deterministic_variant", "gtin_exact"):
        reasons.append("not_explicit_exact_match")
        match = result.match.method
    else:
        match = result.match.method
    # Neither generic staged rows nor the public seed ledger preserve a
    # verifiable Shopify capture time and commercial observation together.
    reasons.append("shopify_capture_provenance_unverified")
    return {"store": store.slug, "raw_id": str(row.id), "match_method": match,
            "tier_a_match": bool(result.match and
                                  result.match.product_variant_id in tier_a_ids and
                                  match in ("deterministic_variant", "gtin_exact")),
            "blocked_by": reasons}


def run(engine, *, cap=200, now=None):
    if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= MAX_CAP:
        raise ValueError("cap must be an integer from 1 to 200")
    now = now or datetime.now(timezone.utc)
    diagnosis = _run_read_only(engine)
    with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            if str(conn.exec_driver_sql("SHOW transaction_read_only").scalar()).lower() not in ("on", "true", "1"):
                raise RuntimeError("read-only mode not enforced")
        elif conn.dialect.name == "sqlite":
            if conn.exec_driver_sql("PRAGMA query_only").scalar() != 1:
                raise RuntimeError("read-only mode not enforced")
        else:
            raise RuntimeError("unsupported database dialect")
        with Session(bind=conn) as session:
            before = catalog_status(session, now=now)
            query = (
                select(IngestionRaw, Store).join(Store, Store.id == IngestionRaw.store_id)
                .where(Store.slug.in_(RETAILERS), IngestionRaw.status.in_(("pending", "unmatched")))
            )
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            rows = session.execute(
                query.order_by(IngestionRaw.created_at.desc(), IngestionRaw.id).limit(cap)
            ).all()
            tier_a_ids = set(session.scalars(select(LegacyVariantIdMap.product_variant_id).where(
                LegacyVariantIdMap.legacy_variant_id.like("VAR-ARAB-%")
            )))
            assessed = [assess_row(session, row, store, tier_a_ids, now) for row, store in rows]
            reasons = Counter(reason for row in assessed for reason in row["blocked_by"])
            by_store = {
                slug: {
                    "examined": sum(row["store"] == slug for row in assessed),
                    "tier_a_exact_matches": sum(
                        row["store"] == slug and row["tier_a_match"] for row in assessed
                    ),
                    "promoted": 0,
                    "blocked_by": dict(Counter(
                        reason for row in assessed if row["store"] == slug
                        for reason in row["blocked_by"]
                    )),
                }
                for slug in RETAILERS
            }
            after = catalog_status(session, now=now)
    return {
        "read_only": True, "generated_at": now.isoformat(), "cap": cap,
        "source": "staged_pending_and_unmatched_only",
        "public_shopify_observations_archived": False,
        "explanation": "Unmatched Shopify proposals and their price/capture time are not archived; wait for the next permitted successful fetch.",
        "staged_total": total, "examined": len(assessed),
        "not_examined_due_to_cap": total - len(assessed),
        "by_store": by_store, "blocked_by": dict(reasons),
        "rows": assessed, "before": before, "after": after,
        "shopify_monitor": diagnosis["shopify_monitor"],
        "latest_shopify_ledger": diagnosis["latest_ledger"]["by_retailer"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cap", type=int, default=MAX_CAP)
    args = parser.parse_args()
    engine = _read_only_engine()
    try:
        print(json.dumps(run(engine, cap=args.cap), ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
