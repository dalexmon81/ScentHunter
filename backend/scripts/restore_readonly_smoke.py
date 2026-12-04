"""Read-only API smoke test for the exact disposable Neon restore clone.

The test refuses to connect to another Neon branch, requires a transaction-
read-only connection and a non-privileged role, and never migrates or writes.
A historical snapshot with no fresh offers is a valid empty-search case: the
API must complete normally and return zero public offers while canonical
identity records remain searchable in the database.
"""
from __future__ import annotations

import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

EXPECTED_DATABASE = os.environ.get("RESTORE_EXPECTED_DATABASE", "scenthunter_offerfirst")
EXPECTED_BRANCH_ID = os.environ.get("RESTORE_EXPECTED_BRANCH_ID", "")
SEARCH_QUERY = os.environ.get("RESTORE_SMOKE_SEARCH_QUERY", "Liquid Brun")


def fail(message: str) -> None:
    raise RuntimeError(message)


def main() -> int:
    if not EXPECTED_BRANCH_ID:
        fail("RESTORE_EXPECTED_BRANCH_ID is required; refusing an unpinned Neon connection")

    os.environ["SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL"] = "1"
    from app.db import make_engine
    from app.api.catalog_search import router

    engine = make_engine()
    try:
        with engine.connect() as conn:
            identity = conn.execute(text("""
                SELECT current_database() AS database_name,
                       current_user AS role_name,
                       current_setting('transaction_read_only') AS transaction_read_only,
                       current_setting('neon.branch_id', true) AS neon_branch_id,
                       r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolbypassrls,
                       has_database_privilege(current_user, current_database(), 'CREATE') AS can_create_schema,
                       has_schema_privilege(current_user, 'public', 'CREATE') AS can_create_public_objects
                FROM pg_roles r
                WHERE r.rolname = current_user
            """)).mappings().one()
            print("DATABASE_IDENTITY", dict(identity))
            if identity["database_name"] != EXPECTED_DATABASE:
                fail(f"Connected to unexpected database: {identity['database_name']!r}")
            if identity["neon_branch_id"] != EXPECTED_BRANCH_ID:
                fail(
                    "Connected to unexpected Neon branch: "
                    f"{identity['neon_branch_id']!r}; expected {EXPECTED_BRANCH_ID!r}"
                )
            if identity["transaction_read_only"] != "on":
                fail("Connection is not transaction_read_only=on; refusing API smoke test")
            if any(identity[key] for key in (
                "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication",
                "rolbypassrls", "can_create_schema", "can_create_public_objects",
            )):
                fail("Database role has elevated privileges; refusing API smoke test")

            revision = conn.execute(text(
                "SELECT version_num FROM alembic_version"
            )).scalar_one()
            print("ALEMBIC_REVISION", revision)
            if revision != "0007_catalog_identity":
                fail(f"Expected 0007_catalog_identity, found {revision!r}")

            catalog = conn.execute(text("""
                SELECT
                    (SELECT count(*) FROM brands) AS canonical_brands,
                    (SELECT count(*) FROM fragrances) AS canonical_products,
                    (SELECT count(*) FROM product_variants) AS canonical_variants,
                    (SELECT count(*) FROM stores) AS retailers,
                    (SELECT count(*) FROM store_products) AS retailer_products,
                    (SELECT count(*) FROM offers) AS offers,
                    (SELECT count(*) FROM price_history) AS price_history,
                    (SELECT count(*) FROM fragrances f
                       WHERE lower(f.name) LIKE :query) AS matching_canonical_products,
                    (SELECT count(*) FROM product_variants v
                       JOIN fragrances f ON f.id = v.fragrance_id
                       WHERE lower(f.name) LIKE :query) AS matching_canonical_variants
            """), {"query": f"%{SEARCH_QUERY.casefold()}%"}).mappings().one()
            print("CANONICAL_CATALOG", dict(catalog))
            if catalog["canonical_products"] < 1 or catalog["canonical_variants"] < 1:
                fail("Canonical catalog is unexpectedly empty")
            if catalog["matching_canonical_products"] < 1:
                fail(f"No canonical product identity matches {SEARCH_QUERY!r}")
            if catalog["matching_canonical_variants"] < 1:
                fail(f"No canonical variant matches {SEARCH_QUERY!r}")

            relations = conn.execute(text("""
                SELECT
                    (SELECT count(*) FROM store_products sp
                       LEFT JOIN stores s ON s.id = sp.store_id
                       WHERE s.id IS NULL) AS store_products_missing_store,
                    (SELECT count(*) FROM store_products sp
                       LEFT JOIN product_variants v ON v.id = sp.product_variant_id
                       WHERE sp.product_variant_id IS NOT NULL AND v.id IS NULL) AS store_products_broken_variant,
                    (SELECT count(*) FROM offers o
                       LEFT JOIN stores s ON s.id = o.store_id
                       LEFT JOIN product_variants v ON v.id = o.product_variant_id
                       LEFT JOIN ingestion_raw r ON r.id = o.ingestion_raw_id
                       WHERE s.id IS NULL OR v.id IS NULL OR r.id IS NULL) AS offers_broken_links,
                    (SELECT count(*) FROM offers o
                       WHERE NOT EXISTS (
                         SELECT 1 FROM match_audit ma
                         WHERE ma.offer_id = o.id
                           AND ma.product_variant_id = o.product_variant_id
                       )) AS offers_missing_match_audit,
                    (SELECT count(*) FROM price_history ph
                       LEFT JOIN offers o ON o.id = ph.offer_id
                       WHERE o.id IS NULL) AS orphan_price_history
            """)).mappings().one()
            print("RELATIONSHIP_CHECKS", dict(relations))
            if any(relations.values()):
                fail("Clone contains broken canonical or retailer relationships")

            fresh = conn.execute(text("""
                SELECT count(*)::bigint
                FROM offers o
                JOIN stores s ON s.id = o.store_id
                JOIN ingestion_raw r ON r.id = o.ingestion_raw_id
                WHERE o.status = 'active'
                  AND s.status = 'active'
                  AND r.status = 'promoted'
                  AND r.product_variant_id = o.product_variant_id
                  AND r.store_id = o.store_id
                  AND o.availability IN ('in_stock', 'out_of_stock')
                  AND o.price > 0
                  AND o.currency = 'EUR'
                  AND o.captured_at >= now() - interval '24 hours'
                  AND o.captured_at <= now()
                  AND (o.valid_until IS NULL OR o.valid_until > now())
                  AND r.raw_payload ->> 'currency_explicit' = 'true'
                  AND EXISTS (
                    SELECT 1 FROM match_audit ma
                    WHERE ma.offer_id = o.id
                      AND ma.product_variant_id = o.product_variant_id
                  )
                  AND o.url ~* '^https?://'
                  AND (
                    lower(split_part(regexp_replace(o.url, '^https?://', ''), '/', 1)) = lower(s.domain)
                    OR lower(split_part(regexp_replace(o.url, '^https?://', ''), '/', 1))
                       LIKE '%.' || lower(s.domain)
                  )
                  AND (
                    s.slug <> 'notino-fr'
                    OR (
                      COALESCE(
                        r.raw_payload ->> 'source_updated_at',
                        r.raw_payload #>> '{refresh_observation,source_updated_at}'
                      ) IS NOT NULL
                      AND (COALESCE(
                        r.raw_payload ->> 'source_updated_at',
                        r.raw_payload #>> '{refresh_observation,source_updated_at}'
                      ))::timestamptz >= now() - interval '12 hours'
                    )
                  )
            """)).scalar_one()
            print("FRESH_PUBLISHABLE_OFFERS_SQL", fresh)

        app = FastAPI(title="ScentHunter restore read-only smoke")
        app.include_router(router)
        with TestClient(app) as client:
            status = client.get("/api/catalog/status")
            print("STATUS_HTTP", status.status_code)
            status.raise_for_status()
            status_payload = status.json()
            print("CATALOG_STATUS", status_payload)
            if status_payload.get("status") != "ready":
                fail("Catalog status did not report ready")
            for field in ("canonical_products", "canonical_variants", "published_offers"):
                if not isinstance(status_payload.get(field), int):
                    fail(f"Catalog status missing integer field: {field}")
            if status_payload["canonical_products"] != catalog["canonical_products"]:
                fail("API status canonical product count differs from the database")
            if status_payload["canonical_variants"] != catalog["canonical_variants"]:
                fail("API status canonical variant count differs from the database")
            if status_payload["published_offers"] != fresh:
                fail(
                    "API status published-offer count differs from the independent "
                    f"read-only SQL gate: {status_payload['published_offers']} != {fresh}"
                )

            search = client.get("/api/catalog/search", params={"q": SEARCH_QUERY})
            print("SEARCH_HTTP", search.status_code)
            search.raise_for_status()
            search_payload = search.json()
            print("SEARCH_SUMMARY", {
                "query": search_payload.get("query"),
                "status": search_payload.get("status"),
                "completed": search_payload.get("completed"),
                "count": search_payload.get("count"),
                "offer_count": search_payload.get("offer_count"),
            })
            if search_payload.get("status") != "completed" or search_payload.get("completed") is not True:
                fail("Catalog search did not complete")
            results = search_payload.get("results")
            if not isinstance(results, list):
                fail("Catalog search response has no results list")
            if not isinstance(search_payload.get("count"), int):
                fail("Catalog search count is not an integer")
            if not isinstance(search_payload.get("offer_count"), int):
                fail("Catalog search offer_count is not an integer")

            nested_offer_count = sum(
                len(item.get("offers", [])) for item in results if isinstance(item, dict)
            )
            if search_payload["count"] != len(results):
                fail("Catalog search count does not match its results array")
            if search_payload["offer_count"] != nested_offer_count:
                fail("Catalog search offer_count does not match nested retailer offers")

            if fresh == 0:
                if results or search_payload["count"] != 0 or search_payload["offer_count"] != 0:
                    fail("Stale snapshot must return a completed empty public search")
                print("SEARCH_EXPECTATION=PASS (historical snapshot; no fresh offers)")
            else:
                if not results or not nested_offer_count:
                    fail(
                        "Fresh publishable offers exist in the clone, but the "
                        f"representative search {SEARCH_QUERY!r} returned no retailer offers"
                    )
                if not any(item.get("offers") for item in results):
                    fail("Search results contain no nested retailer offers")
                print("SEARCH_FIRST_RESULT", {
                    "brand": results[0].get("brand"),
                    "name": results[0].get("name"),
                    "offers": len(results[0].get("offers", [])),
                })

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
