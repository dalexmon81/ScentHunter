import os
import unittest
from decimal import Decimal

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models import Base
from app.models.catalog import Brand, Fragrance, ProductVariant, Store, IngestionRaw, Offer


class PostgreSQLMigrationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = os.environ.get("SCENTHUNTER_CATALOG_DATABASE_URL", "")
        if not url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise unittest.SkipTest("Disposable PostgreSQL service is not configured")
        cls.engine = create_engine(url, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "engine"):
            cls.engine.dispose()

    def test_alembic_head_and_required_schema(self):
        inspector = inspect(self.engine)
        tables = set(inspector.get_table_names())
        self.assertTrue(set(Base.metadata.tables).issubset(tables))
        with self.engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        self.assertEqual(revision, "0008_price_history_idempotency")
        history_columns = {column["name"] for column in inspector.get_columns("price_history")}
        self.assertIn("idempotency_key", history_columns)
        history_indexes = {index["name"]: index for index in inspector.get_indexes("price_history")}
        self.assertTrue(history_indexes["uq_price_history_idempotency_key"]["unique"])
        for table in ("fragrances", "product_variants", "offers", "ingestion_raw", "store_products", "brand_aliases", "fragrance_aliases", "product_variant_aliases", "product_variant_gtins", "discovery_runs", "extraction_runs"):
            self.assertTrue(inspector.get_foreign_keys(table), table)

    def test_json_uuid_numeric_and_transaction_rollback(self):
        from uuid import uuid4

        brand_id, fragrance_id, variant_id, store_id, raw_id, offer_id = [uuid4() for _ in range(6)]
        try:
            with self.engine.begin() as connection:
                connection.execute(
                    text("INSERT INTO brands (id,name,slug,normalized_name) VALUES (:id,'Test Brand',:slug,:slug)"),
                    {"id": brand_id, "slug": "phase2-" + brand_id.hex},
                )
                connection.execute(
                    text("INSERT INTO fragrances (id,brand_id,name,slug) VALUES (:id,:brand,'Test Fragrance',:slug)"),
                    {"id": fragrance_id, "brand": brand_id, "slug": "test-" + fragrance_id.hex},
                )
                connection.execute(
                    text("INSERT INTO product_variants (id,fragrance_id,canonical_key) VALUES (:id,:fragrance,:key)"),
                    {"id": variant_id, "fragrance": fragrance_id, "key": "phase2-" + variant_id.hex},
                )
                connection.execute(
                    text("INSERT INTO stores (id,name,slug) VALUES (:id,'Test Store',:slug)"),
                    {"id": store_id, "slug": "phase2-" + store_id.hex},
                )
                connection.execute(
                    text("INSERT INTO ingestion_raw (id,store_id,raw_payload) VALUES (:id,:store,CAST(:payload AS json))"),
                    {"id": raw_id, "store": store_id, "payload": '{"source":"ci","count":1}'},
                )
                connection.execute(
                    text("""INSERT INTO offers
                    (id,store_id,product_variant_id,ingestion_raw_id,url,price,currency,source,status,availability)
                    VALUES (:id,:store,:variant,:raw,'https://example.invalid/item',:price,'EUR','ci','active','in_stock')"""),
                    {"id": offer_id, "store": store_id, "variant": variant_id, "raw": raw_id, "price": Decimal("12.34")},
                )
                raise RuntimeError("intentional rollback")
        except RuntimeError as exc:
            self.assertEqual(str(exc), "intentional rollback")

        with self.engine.connect() as connection:
            count = connection.execute(
                text("SELECT count(*) FROM offers WHERE id=:id"), {"id": offer_id}
            ).scalar_one()
            self.assertEqual(count, 0)

    def test_foreign_key_rejects_unknown_store(self):
        from uuid import uuid4
        with self.assertRaises(IntegrityError):
            with self.engine.begin() as connection:
                connection.execute(
                    text("INSERT INTO ingestion_raw (id,store_id,raw_payload) VALUES (:id,:store,'{}'::json)"),
                    {"id": uuid4(), "store": uuid4()},
                )

    def test_postgres_catalog_search_returns_a_known_product_and_offer(self):
        from uuid import uuid4
        import json
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api import catalog_search

        brand_id, fragrance_id, variant_id, store_id, raw_id, offer_id, audit_id = [
            uuid4() for _ in range(7)
        ]
        suffix = uuid4().hex
        slug = "phase2-search-" + suffix
        external_id = "phase2-search-" + suffix
        payload = json.dumps({"currency_explicit": True})

        try:
            with self.engine.begin() as connection:
                connection.execute(text(
                    "INSERT INTO brands (id,name,slug,normalized_name) "
                    "VALUES (:id,'Probe House',:slug,:slug)"
                ), {"id": brand_id, "slug": slug})
                connection.execute(text(
                    "INSERT INTO fragrances (id,brand_id,name,slug) "
                    "VALUES (:id,:brand,'Saffron Search Probe',:slug)"
                ), {"id": fragrance_id, "brand": brand_id, "slug": slug})
                connection.execute(text(
                    "INSERT INTO product_variants "
                    "(id,fragrance_id,concentration,size_ml,canonical_key) "
                    "VALUES (:id,:fragrance,'Eau de Parfum',100,:key)"
                ), {"id": variant_id, "fragrance": fragrance_id, "key": slug})
                connection.execute(text(
                    "INSERT INTO stores (id,name,slug,domain,country,currency,status) "
                    "VALUES (:id,'Phase 2 CI Store',:slug,'phase2-ci.example','DE','EUR','active')"
                ), {"id": store_id, "slug": slug})
                connection.execute(text(
                    "INSERT INTO ingestion_raw "
                    "(id,store_id,raw_payload,external_product_id,product_variant_id,status) "
                    "VALUES (:id,:store,CAST(:payload AS json),:external,:variant,'promoted')"
                ), {
                    "id": raw_id, "store": store_id, "payload": payload,
                    "external": external_id, "variant": variant_id,
                })
                connection.execute(text(
                    "INSERT INTO offers "
                    "(id,store_id,product_variant_id,external_product_id,ingestion_raw_id,"
                    "url,price,currency,availability,source,status) "
                    "VALUES (:id,:store,:variant,:external,:raw,"
                    "'https://phase2-ci.example/saffron-search-probe',29.90,'EUR',"
                    "'in_stock','phase2-ci','active')"
                ), {
                    "id": offer_id, "store": store_id, "variant": variant_id,
                    "external": external_id, "raw": raw_id,
                })
                connection.execute(text(
                    "INSERT INTO match_audit (id,offer_id,product_variant_id,method,confidence) "
                    "VALUES (:id,:offer,:variant,'deterministic_ci',1.0)"
                ), {"id": audit_id, "offer": offer_id, "variant": variant_id})

            catalog_search._engine.cache_clear()
            app = FastAPI(title="Phase 2 PostgreSQL catalog search test")
            app.include_router(catalog_search.router)
            with TestClient(app) as client:
                response = client.get(
                    "/api/catalog/search", params={"q": "Saffron Search Probe"}
                )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["status"], "completed")
            self.assertGreaterEqual(result["count"], 1)
            self.assertGreaterEqual(result["offer_count"], 1)
            self.assertTrue(any(
                item["brand"] == "Probe House"
                and item["name"].startswith("Saffron Search Probe")
                and any(offer["store"] == "Phase 2 CI Store" for offer in item["offers"])
                for item in result["results"]
            ))
        finally:
            catalog_search._engine.cache_clear()
            with self.engine.begin() as connection:
                connection.execute(text("DELETE FROM match_audit WHERE id=:id"), {"id": audit_id})
                connection.execute(text("DELETE FROM offers WHERE id=:id"), {"id": offer_id})
                connection.execute(text("DELETE FROM ingestion_raw WHERE id=:id"), {"id": raw_id})
                connection.execute(text("DELETE FROM product_variants WHERE id=:id"), {"id": variant_id})
                connection.execute(text("DELETE FROM fragrances WHERE id=:id"), {"id": fragrance_id})
                connection.execute(text("DELETE FROM brands WHERE id=:id"), {"id": brand_id})
                connection.execute(text("DELETE FROM stores WHERE id=:id"), {"id": store_id})

    def test_catalog_identity_migration_downgrade_preserves_legacy_rows(self):
        """Exercise 0007 upgrade/backfill/downgrade in a disposable PostgreSQL schema."""
        import json
        import os
        import subprocess
        import sys
        from pathlib import Path
        from uuid import uuid4
        from sqlalchemy.engine import make_url

        raw_url = os.environ.get("SCENTHUNTER_CATALOG_DATABASE_URL", "")
        schema = "phase2_down_" + uuid4().hex
        public_engine = create_engine(raw_url, pool_pre_ping=True)
        scoped_engine = None
        try:
            with public_engine.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))

            parsed = make_url(raw_url)
            query = dict(parsed.query)
            query["options"] = f"-csearch_path={schema}"
            scoped_url = parsed.set(query=query)
            scoped_engine = create_engine(scoped_url, pool_pre_ping=True)

            env = dict(os.environ)
            env["SCENTHUNTER_CATALOG_DATABASE_URL"] = scoped_url.render_as_string(
                hide_password=False
            )
            env["SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL"] = "1"
            backend_root = Path(__file__).resolve().parents[1]

            def migrate(action: str, revision: str) -> None:
                result = subprocess.run(
                    [sys.executable, "-m", "alembic", action, revision],
                    cwd=backend_root, env=env, capture_output=True, text=True,
                )
                self.assertEqual(
                    result.returncode, 0,
                    f"alembic {action} {revision} failed:\n{result.stdout}\n{result.stderr}",
                )

            migrate("upgrade", "0006_postgres_ingestion_queue")

            brand_id, fragrance_id, variant_id, store_id, raw_id, offer_id = [
                uuid4() for _ in range(6)
            ]
            suffix = uuid4().hex
            external_id = "legacy-backfill-" + suffix
            with scoped_engine.begin() as connection:
                connection.execute(text(
                    "INSERT INTO brands (id,name,slug,normalized_name) "
                    "VALUES (:id,'Legacy Brand',:slug,:slug)"
                ), {"id": brand_id, "slug": "legacy-brand-" + suffix})
                connection.execute(text(
                    "INSERT INTO fragrances (id,brand_id,name,slug) "
                    "VALUES (:id,:brand,'Legacy Fragrance',:slug)"
                ), {"id": fragrance_id, "brand": brand_id, "slug": "legacy-fragrance-" + suffix})
                connection.execute(text(
                    "INSERT INTO product_variants (id,fragrance_id,canonical_key) "
                    "VALUES (:id,:fragrance,:key)"
                ), {"id": variant_id, "fragrance": fragrance_id, "key": "legacy-variant-" + suffix})
                connection.execute(text(
                    "INSERT INTO stores (id,name,slug,domain,country,currency,status) "
                    "VALUES (:id,'Legacy Store',:slug,'legacy.example','DE','EUR','active')"
                ), {"id": store_id, "slug": "legacy-store-" + suffix})
                connection.execute(text(
                    "INSERT INTO ingestion_raw "
                    "(id,store_id,raw_payload,external_product_id,status,product_variant_id) "
                    "VALUES (:id,:store,CAST(:payload AS json),:external,'matched',:variant)"
                ), {
                    "id": raw_id, "store": store_id,
                    "payload": json.dumps({
                        "product_url": "https://legacy.example/product/1",
                        "title": "Legacy Fragrance Eau de Parfum 100 ml",
                    }),
                    "external": external_id, "variant": variant_id,
                })
                connection.execute(text(
                    "INSERT INTO offers "
                    "(id,store_id,product_variant_id,external_product_id,ingestion_raw_id,"
                    "url,price,currency,availability,source,status) "
                    "VALUES (:id,:store,:variant,:external,:raw,"
                    "'https://legacy.example/product/1',19.90,'EUR',"
                    "'in_stock','legacy-fixture','active')"
                ), {
                    "id": offer_id, "store": store_id, "variant": variant_id,
                    "external": external_id, "raw": raw_id,
                })

            migrate("upgrade", "0007_catalog_identity")
            with scoped_engine.connect() as connection:
                identity = connection.execute(text(
                    "SELECT id,product_variant_id,status FROM store_products "
                    "WHERE store_id=:store AND external_product_id=:external"
                ), {"store": store_id, "external": external_id}).one()
                self.assertEqual(identity.product_variant_id, variant_id)
                self.assertEqual(identity.status, "active")
                linked_ids = connection.execute(text(
                    "SELECT r.store_product_id,o.store_product_id "
                    "FROM ingestion_raw r JOIN offers o ON o.ingestion_raw_id=r.id "
                    "WHERE r.id=:raw"
                ), {"raw": raw_id}).one()
                self.assertEqual(linked_ids[0], identity.id)
                self.assertEqual(linked_ids[1], identity.id)

            migrate("downgrade", "0006_postgres_ingestion_queue")
            with scoped_engine.connect() as connection:
                tables = set(inspect(connection).get_table_names())
                self.assertNotIn("store_products", tables)
                self.assertNotIn("brand_aliases", tables)
                self.assertNotIn("fragrance_aliases", tables)
                self.assertNotIn("product_variant_aliases", tables)
                self.assertNotIn("product_variant_gtins", tables)
                self.assertNotIn("discovery_runs", tables)
                self.assertNotIn("extraction_runs", tables)
                offer_columns = {column["name"] for column in inspect(connection).get_columns("offers")}
                raw_columns = {column["name"] for column in inspect(connection).get_columns("ingestion_raw")}
                self.assertNotIn("store_product_id", offer_columns)
                self.assertNotIn("store_product_id", raw_columns)
                self.assertEqual(
                    connection.execute(text("SELECT count(*) FROM offers WHERE id=:id"), {"id": offer_id}).scalar_one(),
                    1,
                )
                self.assertEqual(
                    connection.execute(text("SELECT count(*) FROM ingestion_raw WHERE id=:id"), {"id": raw_id}).scalar_one(),
                    1,
                )
                self.assertEqual(
                    connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
                    "0006_postgres_ingestion_queue",
                )
        finally:
            if scoped_engine is not None:
                scoped_engine.dispose()
            with public_engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            public_engine.dispose()

    def test_queue_cutover_claim_skips_legacy_backlog_without_mutating_it(self):
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4
        from unittest.mock import patch

        from app.workers import postgres_queue

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=5)
        old_id, new_id = uuid4(), uuid4()
        rows = [
            {
                "id": old_id, "stage": "fetch", "payload": "{}",
                "dedupe": "cutover-old-" + old_id.hex, "available": now - timedelta(hours=1),
                "created": cutoff - timedelta(days=1),
            },
            {
                "id": new_id, "stage": "discover", "payload": '{"store_id":"notino-fr"}',
                "dedupe": "cutover-new-" + new_id.hex, "available": now - timedelta(hours=1),
                "created": now - timedelta(minutes=1),
            },
        ]
        try:
            with self.engine.begin() as connection:
                for row in rows:
                    connection.execute(text("""
                        INSERT INTO ingestion_queue_jobs
                        (id,stage,payload,dedupe_key,status,attempts,max_attempts,available_at,created_at)
                        VALUES (:id,:stage,CAST(:payload AS json),:dedupe,'queued',0,5,:available,:created)
                    """), row)

            with patch.dict(os.environ, {
                "SCENTHUNTER_QUEUE_MIN_CREATED_AT": cutoff.isoformat(),
            }):
                claimed = postgres_queue.claim_next("phase2-cutover-test")
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["id"], new_id)

            with self.engine.connect() as connection:
                states = dict(connection.execute(text("""
                    SELECT id,status FROM ingestion_queue_jobs
                    WHERE id IN (:old_id,:new_id)
                """), {"old_id": old_id, "new_id": new_id}).all())
            self.assertEqual(states[old_id], "queued")
            self.assertEqual(states[new_id], "running")
        finally:
            with self.engine.begin() as connection:
                connection.execute(text("""
                    DELETE FROM ingestion_queue_jobs WHERE id IN (:old_id,:new_id)
                """), {"old_id": old_id, "new_id": new_id})


if __name__ == "__main__":
    unittest.main()
