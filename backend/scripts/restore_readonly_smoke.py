"""Read-only catalog smoke test for a disposable Neon restore clone.

The 0007 path checks referential integrity, runs the canonical search against
the snapshot's own historical offer time, and separately verifies that the
public HTTP API correctly hides offers that are stale at the current time.
The clone is never migrated or modified.
"""
from __future__ import annotations

import os
import sys
from datetime import timedelta, timezone
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

EXPECTED_DATABASE = os.environ.get("RESTORE_EXPECTED_DATABASE", "scenthunter_offerfirst")
SEARCH_QUERY = os.environ.get("RESTORE_SMOKE_SEARCH_QUERY", "Vulcan Feu")


def fail(message: str) -> None:
    raise RuntimeError(message)


def require_zeroes(values: dict, keys: tuple[str, ...]) -> None:
    failures = {key: values[key] for key in keys if values[key] != 0}
    if failures:
        fail(f"Catalog referential-integrity checks failed: {failures}")


def main() -> int:
    os.environ["SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL"] = "1"
    from app.db import make_engine
    from app.api.catalog_search import router
    from app.models import Offer
    from app.search.catalog import catalog_status, search_catalog

    engine = make_engine()
    try:
        with engine.connect() as conn:
            identity = conn.execute(text("""
                SELECT current_database() AS database_name,
                       current_user AS role_name,
                       current_setting('transaction_read_only') AS transaction_read_only,
                       r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolbypassrls,
                       has_database_privilege(current_user, current_database(), 'CREATE') AS can_create_schema,
                       has_schema_privilege(current_user, 'public', 'CREATE') AS can_create_public_objects
                FROM pg_roles r
                WHERE r.rolname = current_user
            """)).mappings().one()
            print("DATABASE_IDENTITY", dict(identity))
            if identity["database_name"] != EXPECTED_DATABASE:
                fail(f"Connected to unexpected database: {identity['database_name']!r}")
            if identity["transaction_read_only"] != "on":
                fail("Connection is not transaction_read_only=on; refusing API smoke test")
            if any(identity[key] for key in (
                "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication",
                "rolbypassrls", "can_create_schema", "can_create_public_objects",
            )):
                fail("Database role has elevated privileges; refusing API smoke test")

            schema_shape = conn.execute(text("""
                SELECT
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND table_name = 'offers'
                          AND column_name = 'store_product_id'
                    ) AS offers_has_store_product_id,
                    EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND table_name = 'ingestion_raw'
                          AND column_name = 'store_product_id'
                    ) AS raw_has_store_product_id
            """)).mappings().one()
            print("CATALOG_SCHEMA_SHAPE", dict(schema_shape))
            if schema_shape["offers_has_store_product_id"] and schema_shape["raw_has_store_product_id"]:
                revision = "0007_catalog_identity"
            elif not schema_shape["offers_has_store_product_id"] and not schema_shape["raw_has_store_product_id"]:
                revision = "0006_postgres_ingestion_queue"
            else:
                fail("Restore clone has a partial Phase 2 store_product_id schema")

            if revision == "0006_postgres_ingestion_queue":
                # Historical compatibility path. Do not migrate the old clone.
                counts = conn.execute(text("""
                    SELECT
                        (SELECT count(*) FROM fragrances) AS canonical_products,
                        (SELECT count(*) FROM product_variants) AS canonical_variants,
                        (SELECT count(*) FROM stores WHERE status = 'active') AS active_stores,
                        (SELECT count(*) FROM offers WHERE status = 'active') AS active_offers
                """)).mappings().one()
                print("CATALOG_STATUS_SQL", dict(counts))
                rows = conn.execute(text("""
                    SELECT b.name AS brand, f.name AS fragrance, s.name AS store,
                           s.domain, o.price, o.currency, o.url
                    FROM offers o
                    JOIN stores s ON s.id = o.store_id
                    JOIN ingestion_raw raw ON raw.id = o.ingestion_raw_id
                    JOIN product_variants pv ON pv.id = o.product_variant_id
                    JOIN fragrances f ON f.id = pv.fragrance_id
                    JOIN brands b ON b.id = f.brand_id
                    WHERE lower(f.name) LIKE :query
                      AND o.status = 'active'
                      AND s.status = 'active'
                      AND raw.status = 'promoted'
                      AND raw.product_variant_id = o.product_variant_id
                      AND raw.store_id = o.store_id
                      AND o.availability = 'in_stock'
                      AND o.price > 0
                      AND o.currency = 'EUR'
                      AND o.captured_at >= now() - interval '24 hours'
                      AND o.captured_at <= now()
                      AND (o.valid_until IS NULL OR o.valid_until > now())
                      AND raw.raw_payload ->> 'currency_explicit' = 'true'
                      AND EXISTS (
                          SELECT 1 FROM match_audit ma
                          WHERE ma.offer_id = o.id
                            AND ma.product_variant_id = o.product_variant_id
                      )
                    ORDER BY o.price, o.id
                    LIMIT 10
                """), {"query": f"%{SEARCH_QUERY.casefold()}%"}).mappings().all()
                valid_rows = []
                for row in rows:
                    host = (urlsplit(row["url"]).hostname or "").lower().rstrip(".")
                    domain = (row["domain"] or "").lower().rstrip(".")
                    if domain and (host == domain or host.endswith("." + domain)):
                        valid_rows.append(row)
                if not valid_rows:
                    fail(f"0006 read-only SQL search found no current publishable offer for {SEARCH_QUERY!r}")
                print("LEGACY_0006_SEARCH_ROWS", len(valid_rows))

            elif revision == "0007_catalog_identity":
                fk_count = conn.execute(text("""
                    SELECT count(*) FROM information_schema.table_constraints
                    WHERE table_schema = current_schema() AND constraint_type = 'FOREIGN KEY'
                """)).scalar_one()
                if fk_count < 1:
                    fail("Canonical schema has no foreign-key constraints")
                print("CANONICAL_FOREIGN_KEYS", fk_count)

                integrity = conn.execute(text("""
                    SELECT
                      (SELECT count(*) FROM store_products sp
                       LEFT JOIN stores s ON s.id = sp.store_id WHERE s.id IS NULL) AS store_products_missing_store,
                      (SELECT count(*) FROM store_products sp
                       LEFT JOIN product_variants v ON v.id = sp.product_variant_id
                       WHERE sp.product_variant_id IS NOT NULL AND v.id IS NULL) AS store_products_broken_variant,
                      (SELECT count(*) FROM store_products
                       WHERE status = 'active' AND product_variant_id IS NULL) AS active_store_products_unlinked,
                      (SELECT count(*) FROM ingestion_raw r
                       LEFT JOIN stores s ON s.id = r.store_id WHERE s.id IS NULL) AS raw_missing_store,
                      (SELECT count(*) FROM ingestion_raw r
                       LEFT JOIN store_products sp ON sp.id = r.store_product_id
                       WHERE r.store_product_id IS NOT NULL
                         AND (sp.id IS NULL OR sp.store_id IS DISTINCT FROM r.store_id)) AS raw_broken_store_product,
                      (SELECT count(*) FROM ingestion_raw r
                       LEFT JOIN product_variants v ON v.id = r.product_variant_id
                       WHERE r.product_variant_id IS NOT NULL AND v.id IS NULL) AS raw_broken_variant,
                      (SELECT count(*) FROM offers o
                       LEFT JOIN stores s ON s.id = o.store_id
                       LEFT JOIN product_variants v ON v.id = o.product_variant_id
                       LEFT JOIN ingestion_raw r ON r.id = o.ingestion_raw_id
                       WHERE s.id IS NULL OR v.id IS NULL OR r.id IS NULL
                         OR r.status <> 'promoted'
                         OR r.store_id IS DISTINCT FROM o.store_id
                         OR r.product_variant_id IS DISTINCT FROM o.product_variant_id
                         OR NOT EXISTS (
                           SELECT 1 FROM match_audit ma
                           WHERE ma.offer_id = o.id
                             AND ma.product_variant_id = o.product_variant_id
                         )) AS offers_with_broken_identity,
                      (SELECT count(*) FROM price_history ph
                       LEFT JOIN offers o ON o.id = ph.offer_id WHERE o.id IS NULL) AS orphan_price_history
                """)).mappings().one()
                integrity = dict(integrity)
                print("CATALOG_REFERENTIAL_INTEGRITY", integrity)
                require_zeroes(integrity, tuple(integrity))

                # The API must use the current clock and return no stale offer.
                # Historical search below independently proves that catalog
                # matching and retailer-offer nesting work on this same clone.
                with Session(engine) as session:
                    latest_capture = session.scalar(select(func.max(Offer.captured_at)))
                    if latest_capture is None:
                        fail("Clone has no captured offer timestamp for historical search")
                    historical_as_of = latest_capture.replace(tzinfo=timezone.utc) if latest_capture.tzinfo is None else latest_capture.astimezone(timezone.utc)
                    historical_as_of += timedelta(hours=1)
                    historical_status = catalog_status(session, now=historical_as_of)
                    historical_search = search_catalog(session, SEARCH_QUERY, now=historical_as_of)
                    print("HISTORICAL_SNAPSHOT_AS_OF", historical_as_of.isoformat())
                    print("HISTORICAL_CATALOG_STATUS", historical_status)
                    print("HISTORICAL_SEARCH_SUMMARY", {
                        "query": historical_search.get("query"),
                        "status": historical_search.get("status"),
                        "completed": historical_search.get("completed"),
                        "count": historical_search.get("count"),
                        "offer_count": historical_search.get("offer_count"),
                    })
                    if historical_status.get("status") != "ready":
                        fail("Historical catalog status did not report ready")
                    if historical_status.get("published_offers", 0) < 1:
                        fail("Snapshot has no historically publishable offers at the derived snapshot time")
                    historical_results = historical_search.get("results")
                    if not isinstance(historical_results, list) or not historical_results:
                        fail(f"Historical canonical search returned no product for {SEARCH_QUERY!r}")
                    if historical_search.get("offer_count", 0) < 1:
                        fail("Historical canonical search returned no nested retailer offers")
                    if not any(item.get("offers") for item in historical_results):
                        fail("Historical search results contain no nested retailer offers")
                    print("HISTORICAL_SEARCH_FIRST_RESULT", {
                        "brand": historical_results[0].get("brand"),
                        "name": historical_results[0].get("name"),
                        "offers": len(historical_results[0].get("offers", [])),
                    })

                app = FastAPI(title="ScentHunter restore read-only smoke")
                app.include_router(router)
                with TestClient(app) as client:
                    status = client.get("/api/catalog/status")
                    print("STATUS_HTTP", status.status_code)
                    status.raise_for_status()
                    status_payload = status.json()
                    print("CURRENT_CATALOG_STATUS", status_payload)
                    if status_payload.get("status") != "ready":
                        fail("Current API catalog status did not report ready")
                    for field in ("canonical_products", "canonical_variants", "published_offers"):
                        if not isinstance(status_payload.get(field), int):
                            fail(f"Catalog status missing integer field: {field}")
                    if status_payload["canonical_products"] < 1 or status_payload["canonical_variants"] < 1:
                        fail("Current catalog status reports an empty canonical catalog")

                    search = client.get("/api/catalog/search", params={"q": SEARCH_QUERY})
                    print("SEARCH_HTTP", search.status_code)
                    search.raise_for_status()
                    search_payload = search.json()
                    print("CURRENT_SEARCH_SUMMARY", {
                        "query": search_payload.get("query"),
                        "status": search_payload.get("status"),
                        "completed": search_payload.get("completed"),
                        "count": search_payload.get("count"),
                        "offer_count": search_payload.get("offer_count"),
                    })
                    if search_payload.get("status") != "completed" or search_payload.get("completed") is not True:
                        fail("Current catalog search did not complete")
                    results = search_payload.get("results")
                    if not isinstance(results, list):
                        fail("Current catalog search response has no results list")
                    if status_payload["published_offers"] == 0:
                        if results or search_payload.get("count") != 0 or search_payload.get("offer_count") != 0:
                            fail("Stale snapshot unexpectedly exposed products/offers in public search")
                        print("CURRENT_SEARCH_EXPECTED_EMPTY=PASS (no offers pass the 24-hour freshness gate)")
                    else:
                        if not results or search_payload.get("offer_count", 0) < 1:
                            fail(f"Fresh clone has no public search results for {SEARCH_QUERY!r}")
                        if not any(item.get("offers") for item in results):
                            fail("Current search results contain no nested retailer offers")
                        print("CURRENT_SEARCH_HAS_FRESH_OFFERS=PASS")

        print("RESTORE_READ_ONLY_SMOKE_RESULT=PASS")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"RESTORE_READ_ONLY_SMOKE_RESULT=FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
