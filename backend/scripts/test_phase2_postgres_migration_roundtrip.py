"""Disposable PostgreSQL migration round-trip test for Phase 2.

This script is intended only for a throwaway database created by CI. It builds
Phase 1 data at revision 0006, upgrades to 0007, verifies retailer identity
backfill, repeats the upgrade, downgrades, checks historical data preservation,
and upgrades again. It never targets a configured production URL by default.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

DATABASE_URL = os.environ.get("SCENTHUNTER_CATALOG_DATABASE_URL", "")
if not DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://")):
    raise SystemExit("REFUSED: a disposable PostgreSQL URL is required")
if os.environ.get("SCENTHUNTER_PHASE2_DISPOSABLE_DB") != "1":
    raise SystemExit("REFUSED: set SCENTHUNTER_PHASE2_DISPOSABLE_DB=1 only in isolated CI")

config = Config(str(BACKEND / "alembic.ini"))
engine = create_engine(DATABASE_URL, pool_pre_ping=True)


def revision() -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def count(table: str) -> int:
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


try:
    command.upgrade(config, "0006_postgres_ingestion_queue")
    require(revision() == "0006_postgres_ingestion_queue", "could not establish revision 0006")

    ids = {name: uuid.uuid4() for name in (
        "brand", "fragrance", "variant", "store", "raw", "offer", "history"
    )}
    suffix = uuid.uuid4().hex
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO brands (id,name,slug,normalized_name)
            VALUES (:id,'Phase2 Roundtrip Brand',:slug,:slug)
        """), {"id": ids["brand"], "slug": "phase2-roundtrip-" + suffix})
        connection.execute(text("""
            INSERT INTO fragrances (id,brand_id,name,slug)
            VALUES (:id,:brand,'Phase2 Roundtrip Fragrance',:slug)
        """), {
            "id": ids["fragrance"], "brand": ids["brand"],
            "slug": "phase2-roundtrip-" + suffix,
        })
        connection.execute(text("""
            INSERT INTO product_variants
              (id,fragrance_id,concentration,size_ml,gtin,canonical_key)
            VALUES (:id,:fragrance,'Eau de Parfum',100,'4006381333931',:key)
        """), {
            "id": ids["variant"], "fragrance": ids["fragrance"],
            "key": "phase2-roundtrip-" + suffix,
        })
        connection.execute(text("""
            INSERT INTO stores (id,name,slug,currency,status)
            VALUES (:id,'Phase2 Roundtrip Store',:slug,'EUR','active')
        """), {"id": ids["store"], "slug": "phase2-roundtrip-" + suffix})
        connection.execute(text("""
            INSERT INTO ingestion_raw
              (id,store_id,raw_payload,external_product_id,status,product_variant_id)
            VALUES (:id,:store,CAST(:payload AS json),:external,'promoted',:variant)
        """), {
            "id": ids["raw"], "store": ids["store"],
            "payload": '{"title":"Phase2 Roundtrip Fragrance EDP 100 ml",'
                       '"product_url":"https://roundtrip.example/item"}',
            "external": "retailer-sku-" + suffix, "variant": ids["variant"],
        })
        connection.execute(text("""
            INSERT INTO offers
              (id,ingestion_raw_id,store_id,product_variant_id,external_product_id,
               url,price,currency,availability,source,status)
            VALUES (:id,:raw,:store,:variant,:external,
                    'https://roundtrip.example/item',42.50,'EUR','in_stock',
                    'phase2-roundtrip','active')
        """), {
            "id": ids["offer"], "raw": ids["raw"], "store": ids["store"],
            "variant": ids["variant"], "external": "retailer-sku-" + suffix,
        })
        connection.execute(text("""
            INSERT INTO price_history (id,offer_id,price,currency,availability)
            VALUES (:id,:offer,42.50,'EUR','in_stock')
        """), {"id": ids["history"], "offer": ids["offer"]})

    baseline = {
        table: count(table)
        for table in ("brands", "fragrances", "product_variants", "stores",
                      "ingestion_raw", "offers", "price_history")
    }

    command.upgrade(config, "head")
    require(revision() == "0007_catalog_identity", "first upgrade did not reach 0007")
    inspector = inspect(engine)
    required_tables = {
        "store_products", "brand_aliases", "fragrance_aliases",
        "product_variant_aliases", "product_variant_gtins",
        "discovery_runs", "extraction_runs",
    }
    require(required_tables.issubset(set(inspector.get_table_names())),
            "one or more Phase 2 tables are missing")

    with engine.connect() as connection:
        linked = connection.execute(text("""
            SELECT sp.id, sp.product_variant_id, sp.status,
                   raw.store_product_id AS raw_link, offer.store_product_id AS offer_link
            FROM store_products sp
            JOIN ingestion_raw raw ON raw.store_product_id = sp.id
            JOIN offers offer ON offer.store_product_id = sp.id
            WHERE sp.store_id=:store AND sp.external_product_id=:external
        """), {
            "store": ids["store"], "external": "retailer-sku-" + suffix,
        }).mappings().one()
        require(linked["product_variant_id"] == ids["variant"],
                "backfill failed to attach existing canonical variant")
        require(linked["status"] == "active", "active offer did not activate store product")
        require(linked["raw_link"] == linked["offer_link"] == linked["id"],
                "raw and offer do not share the same retailer identity")
        gtin = connection.execute(text("""
            SELECT normalized_gtin, verification_status
            FROM product_variant_gtins WHERE product_variant_id=:variant
        """), {"variant": ids["variant"]}).mappings().one()
        require(gtin["normalized_gtin"] == "4006381333931",
                "legacy GTIN was not backfilled")
        require(gtin["verification_status"] == "legacy",
                "legacy GTIN was incorrectly promoted to verified")
        require(connection.execute(text("""
            SELECT count(*) FROM price_history WHERE id=:id
        """), {"id": ids["history"]}).scalar_one() == 1,
                "price history was not preserved on upgrade")

    first_store_product_count = count("store_products")
    command.upgrade(config, "head")
    require(revision() == "0007_catalog_identity", "second upgrade changed revision")
    require(count("store_products") == first_store_product_count,
            "second upgrade unexpectedly changed store product count")

    command.downgrade(config, "0006_postgres_ingestion_queue")
    require(revision() == "0006_postgres_ingestion_queue", "downgrade did not reach 0006")
    inspector = inspect(engine)
    remaining = set(inspector.get_table_names())
    require(not (required_tables & remaining), "downgrade left Phase 2 tables behind")
    require("store_product_id" not in {
        column["name"] for column in inspector.get_columns("offers")
    }, "downgrade left offers.store_product_id behind")
    require("store_product_id" not in {
        column["name"] for column in inspector.get_columns("ingestion_raw")
    }, "downgrade left ingestion_raw.store_product_id behind")
    for table, expected in baseline.items():
        require(count(table) == expected, f"downgrade changed historical {table} rows")
    with engine.connect() as connection:
        require(connection.execute(text(
            "SELECT count(*) FROM price_history WHERE id=:id"
        ), {"id": ids["history"]}).scalar_one() == 1,
            "downgrade deleted price history")
        require(connection.execute(text(
            "SELECT gtin FROM product_variants WHERE id=:id"
        ), {"id": ids["variant"]}).scalar_one() == "4006381333931",
            "downgrade changed the legacy GTIN source column")

    command.upgrade(config, "head")
    require(revision() == "0007_catalog_identity", "re-upgrade did not reach 0007")
    command.upgrade(config, "head")
    require(count("store_products") == first_store_product_count,
            "re-upgrade did not reproduce the same retailer identity count")
    with engine.connect() as connection:
        require(connection.execute(text("""
            SELECT count(*) FROM offers o
            JOIN ingestion_raw r ON r.id=o.ingestion_raw_id
            WHERE o.id=:offer AND o.store_product_id=r.store_product_id
        """), {"offer": ids["offer"]}).scalar_one() == 1,
            "re-upgrade did not restore the common retailer identity link")
        require(connection.execute(text(
            "SELECT count(*) FROM price_history WHERE id=:id"
        ), {"id": ids["history"]}).scalar_one() == 1,
            "re-upgrade changed historical price history")

    print({
        "status": "PASS",
        "postgresql": engine.dialect.server_version_info,
        "revision": revision(),
        "baseline_rows_preserved": baseline,
        "store_products_after_reupgrade": count("store_products"),
        "upgrade_twice": "PASS",
        "downgrade_preserves_history": "PASS",
        "reupgrade_idempotent": "PASS",
        "production_database_touched": False,
    })
finally:
    engine.dispose()
