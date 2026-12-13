"""Read-only samples of unresolved retailer identity facts for matching analysis."""
from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.orm import Session

from scripts.coverage_discovery_batch import _pending_rows
from scripts.diagnose_offer_freshness import _read_only_engine, _verify_session_read_only


def _diagnose_rows(rows: list[dict], examples_per_reason: int = 8) -> dict:
    from collections import Counter, defaultdict

    classes = {
        "no_exact_canonical_name_and_brand_match": "fixable_matching",
        "incomplete_variant_identity": "fixable_matching",
        "canonical_concentration_conflict": "fixable_matching",
        "retailer_identity_metadata_conflict:concentration": "fixable_matching",
        "canonical_product_has_no_declared_variants": "catalog_gap",
        "explicit_size_has_no_canonical_variant": "catalog_gap",
        "retailer_fragrance_not_in_catalog": "catalog_gap",
        "no_candidates": "not_sellable_or_unknown",
    }
    counts = Counter(row.get("reason") or "unknown" for row in rows)
    examples = defaultdict(list)
    for row in rows:
        reason = row.get("reason") or "unknown"
        if len(examples[reason]) >= examples_per_reason:
            continue
        payload = row.get("_payload") if isinstance(row.get("_payload"), dict) else {}
        source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
        attributes = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else {}
        identity = payload.get("identity") if isinstance(payload.get("identity"), dict) else {}
        offer = payload.get("offer") if isinstance(payload.get("offer"), dict) else {}

        def unwrap(value):
            return value.get("value") if isinstance(value, dict) else value

        def first(*values):
            for value in values:
                value = unwrap(value)
                if value is not None and value != "":
                    return value
            return None

        examples[reason].append({
            "store": row.get("store"),
            "reason": reason,
            "title": first(payload.get("raw_name"), payload.get("name"), payload.get("title"),
                           source.get("source_name"), source.get("name"), row.get("title")),
            "brand": first(payload.get("brand_raw"), payload.get("brand"),
                           source.get("source_brand"), source.get("brand"), row.get("brand")),
            "name": first(payload.get("raw_name"), payload.get("name"),
                          source.get("source_name"), source.get("name"), row.get("name")),
            "concentration": first(payload.get("concentration"), attributes.get("concentration"),
                                   row.get("concentration")),
            "size_ml": first(payload.get("size_ml"), attributes.get("size_ml"), row.get("size_ml")),
            "sku": first(payload.get("sku"), identity.get("sku"), row.get("sku")),
            "gtin": first(payload.get("gtin"), identity.get("gtin"),
                          payload.get("ean"), payload.get("ean13"), identity.get("barcode")),
            "price": first(payload.get("price"), payload.get("price_num"),
                           offer.get("price"), payload.get("price_amount"), payload.get("sale_price")),
            "currency": first(payload.get("currency"), offer.get("currency"), payload.get("currency_code")),
            "currency_explicit": first(payload.get("currency_explicit"), offer.get("currency_explicit")),
            "availability": first(payload.get("availability"), offer.get("availability"),
                                  payload.get("availability_status"), payload.get("stock_status")),
            "updated_at": row.get("updated_at"),
            "url": first(payload.get("product_url"), payload.get("url"),
                         source.get("url"), row.get("url")),
        })
    groups = [{
        "reason": reason,
        "count": count,
        "class": classes.get(reason, "not_sellable_or_unknown"),
        "examples": examples[reason],
    } for reason, count in counts.most_common()]
    return {
        "total_pending": len(rows),
        "groups": groups,
        "summary_line": "PENDING " + " ".join(f"{g['reason']}={g['count']}" for g in groups),
    }


def main() -> int:
    engine = _read_only_engine()
    try:
        with engine.connect() as connection:
            _verify_session_read_only(connection)
            try:
                transaction_read_only = connection.exec_driver_sql(
                    "SHOW transaction_read_only"
                ).scalar()
                if str(transaction_read_only).lower() not in {"on", "true", "1"}:
                    raise RuntimeError("PostgreSQL transaction is not read-only.")
                with Session(bind=connection) as session:
                    rows = _pending_rows(session, limit=1000)
                    reports = {}
                    for store in ("easycosmetic-de", "parfumzentrum-de", "sabina-es"):
                        selected = [row for row in rows if row.get("store") == store]
                        reports[store] = _diagnose_rows(selected, examples_per_reason=8)
                print(json.dumps({
                    "read_only": True,
                    "sample_limit_total": 1000,
                    "stores": reports,
                }, ensure_ascii=False, default=str, indent=2))
            finally:
                try:
                    connection.rollback()
                except Exception:
                    pass
                try:
                    connection.exec_driver_sql("SET default_transaction_read_only = off")
                except Exception as exc:
                    print(f"WARNING: could not reset read-only flag: {exc}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
