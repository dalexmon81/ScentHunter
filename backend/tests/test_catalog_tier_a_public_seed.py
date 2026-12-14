import json
import sys
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.perfumemarket_shopify import StoreEvidence
from app.connectors.perfumemarket_shopify import collect_catalog as collect_market
from app.connectors.shopify_orioudh_live import CurrencyEvidence
from app.connectors.shopify_orioudh_live import collect_catalog as collect_orioudh
from app.models import Base, Brand, Fragrance, Offer, ProductVariant, ProductVariantGtin
from scripts import catalog_arab_public_diagnosis as diagnosis
from scripts import catalog_tier_a_seed as seed


NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
GTIN = "2000000000015"  # Synthetic GS1-valid identifier.


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE automation_ledger (id INTEGER PRIMARY KEY, "
            "kind TEXT NOT NULL, detail JSON NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
    yield engine
    engine.dispose()


def product(variant_id, brand, scent, *, sku, product_type):
    return {
        "title": f"{brand} {scent} EDP 100 ml",
        "vendor": brand,
        "handle": scent.lower().replace(" ", "-"),
        "product_type": product_type,
        "variants": [{
            "id": variant_id, "title": "Default Title", "sku": sku,
            "price": "32.50", "available": True,
        }],
    }


@pytest.fixture
def public_data():
    ori_products = [
        product(101, "French Avenue", "Azure Lantern", sku="ori-101", product_type="Unisex"),
        product(102, "Paris Corner", "Amber Orchard", sku="ori-102", product_type="Unisex"),
        product(103, "French Avenue", "Moon Library", sku="ori-103", product_type="Unisex"),
    ]
    market_products = [
        product(201, "French Avenue", "Azure Lantern", sku="market-201", product_type="Perfume"),
        product(202, "Paris Corner", "Amber Orchard", sku="market-202", product_type="Perfume"),
        product(203, "Paris Corner", "Velvet Nebula", sku=GTIN, product_type="Perfume"),
    ]
    ori = collect_orioudh(
        lambda _: (200, {"products": ori_products}), "orioudh",
        captured_at=NOW,
        currency_evidence=CurrencyEvidence(
            "orioudh", "EUR", "https://orioudh.com/products/example", NOW, True,
        ),
        now=NOW, sleep=lambda _: None,
    )
    market = collect_market(
        lambda _: (200, {"products": market_products}), captured_at=NOW,
        evidence=StoreEvidence(
            "EUR", "https://perfumemarket.eu/products/example", True, True,
            "https://perfumemarket.eu/products/example", NOW,
        ),
        now=NOW, sleep=lambda _: None,
    )
    collections = {"orioudh": ori, "perfumemarket": market}
    assert all(c.complete and not c.rejected for c in collections.values())
    proposals = {
        retailer: diagnosis._as_proposals(c.proposals, retailer)
        for retailer, c in collections.items()
    }
    metadata = {
        retailer: {
            "complete": c.complete, "pages_fetched": c.pages_fetched,
            "products_seen": c.products_seen, "proposals": len(c.proposals),
            "stop_reason": c.stop_reason, "rejected_by_reason": {},
        }
        for retailer, c in collections.items()
    }
    return proposals, metadata


def table_counts(db):
    with db.connect() as conn:
        names = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).scalars().all()
        return {
            name: conn.exec_driver_sql(
                f'SELECT count(*) FROM "{name.replace(chr(34), chr(34) * 2)}"'
            ).scalar_one()
            for name in names
        }


def dry(db, public_data, *, cap=200):
    statements = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())

    with db.connect() as conn:
        conn.exec_driver_sql("PRAGMA query_only = ON")
        changes_before = conn.connection.driver_connection.total_changes
    event.listen(db, "before_cursor_execute", trace)
    try:
        result = seed.run(db, cap=cap, apply=False, public_data=public_data)
        with db.connect() as conn:
            assert conn.connection.driver_connection.total_changes == changes_before
    finally:
        event.remove(db, "before_cursor_execute", trace)
        with db.connect() as conn:
            conn.exec_driver_sql("PRAGMA query_only = OFF")
    assert not any(
        statement.startswith(("INSERT ", "UPDATE ", "DELETE ", "REPLACE ", "CREATE ", "DROP "))
        for statement in statements
    )
    return result


def test_public_dry_run_counts_evidence_and_no_writes(db, public_data):
    proposals, _ = public_data
    assert Counter({retailer: len(rows) for retailer, rows in proposals.items()}) == {
        "orioudh": 3, "perfumemarket": 3,
    }
    assert Counter(row["vendor"] for rows in proposals.values() for row in rows) == {
        "French Avenue": 3, "Paris Corner": 3,
    }
    assert [row["gtin"] for row in proposals["perfumemarket"]] == [None, None, GTIN]
    assert all(row["product_type"] == "Perfume" for row in proposals["perfumemarket"])
    before = table_counts(db)
    report = dry(db, public_data)
    assert table_counts(db) == before
    assert report["before"] == report["after"]
    assert report["counts"]["proposals"] == 6
    assert report["source"] == "public_shopify"
    assert report["proposals_by_retailer"] == {
        "orioudh": {"collected": 3, "unique": 3},
        "perfumemarket": {"collected": 3, "unique": 3},
    }
    assert report["proposals_by_brand"] == {"French Avenue": 3, "Paris Corner": 3}
    assert report["counts"]["identities"] == 4
    assert report["counts"]["seed_variants"] == 3
    assert report["counts"]["seed_products"] == 3
    assert report["counts"]["review"] == 1
    assert report["review_queue"][0]["reason"] == "single_retailer_no_gtin"
    assert Counter(p["brand_name"] for p in report["additions"]["products"]) == {
        "French Avenue": 1, "Paris Corner": 2,
    }
    outcomes = report["identity_outcomes"]
    shared = [o for o in outcomes if o["retailers"] == ["orioudh", "perfumemarket"]]
    assert len(shared) == 2
    assert all(o["count"] == 2 and o["outcome"] == "tier_a" for o in shared)
    variants = report["additions"]["variants"]
    assert len({v["variant_id"] for v in variants}) == 3
    for variant in (v for v in variants if not v["gtins"]):
        assert len(variant["source_urls"]) == 2
        assert len(set(variant["source_urls"])) == 2
    assert [v["gtins"] for v in variants if v["gtins"]] == [[GTIN]]


def test_duplicate_proposal_is_deduplicated_deterministically(db, public_data):
    duplicate = deepcopy(public_data)
    duplicate[0]["orioudh"].append(deepcopy(duplicate[0]["orioudh"][0]))
    report = dry(db, duplicate)
    assert report["proposals_by_retailer"]["orioudh"] == {"collected": 4, "unique": 3}
    assert report["counts"]["proposals"] == 6
    assert report["additions"] == dry(db, public_data)["additions"]


def test_conflicting_duplicate_public_url_is_rejected(db, public_data):
    duplicate = deepcopy(public_data)
    row = deepcopy(duplicate[0]["orioudh"][0])
    row["title"] = "French Avenue Different EDP 100 ml"
    duplicate[0]["orioudh"].append(row)
    before = table_counts(db)
    with pytest.raises(RuntimeError, match="conflicting public proposal URL"):
        seed.run(db, apply=True, public_data=duplicate)
    assert table_counts(db) == before


def test_public_dry_run_cap_applies_to_identities(db, public_data):
    before = table_counts(db)
    report = dry(db, public_data, cap=1)
    assert table_counts(db) == before
    assert report["counts"]["cap"] == 1
    assert report["counts"]["seed_variants"] == 1
    assert report["counts"]["truncated_over_cap"] == 2
    assert len(report["additions"]["variants"]) == 1
    assert sum(o["outcome"] == "tier_a_truncated" for o in report["identity_outcomes"]) == 2


def test_public_dry_run_enforces_hard_cap_of_200(db, public_data):
    rows = {}
    for retailer in ("orioudh", "perfumemarket"):
        template = public_data[0][retailer][0]
        rows[retailer] = [
            {**template, "title": f"French Avenue Azure Lantern {i} EDP 100 ml",
             "url": f"{template['url']}-{i}"}
            for i in range(201)
        ]
    report = dry(db, (rows, public_data[1]))
    assert len(report["additions"]["variants"]) == 200
    assert report["counts"]["truncated_over_cap"] == 1


def test_incomplete_public_collection_dry_run_and_apply_rollback(db, public_data):
    incomplete = deepcopy(public_data)
    incomplete[1]["perfumemarket"].update(complete=False, stop_reason="http_429")
    before = table_counts(db)
    report = dry(db, incomplete)
    assert report["collection"]["perfumemarket"]["complete"] is False
    assert report["collection"]["perfumemarket"]["stop_reason"] == "http_429"
    assert report["collection"]["orioudh"]["complete"] is True
    assert table_counts(db) == before
    with pytest.raises((RuntimeError, ValueError), match="(?i)(incomplete|429)"):
        seed.run(db, apply=True, public_data=incomplete)
    assert table_counts(db) == before


def test_default_apply_collects_and_refuses_incomplete_before_database(monkeypatch, public_data):
    incomplete = deepcopy(public_data)
    incomplete[1]["orioudh"].update(complete=False, stop_reason="http_429")
    monkeypatch.setattr(seed, "collect_public_proposals", lambda: incomplete)

    class NoDatabase:
        def connect(self):
            pytest.fail("database must not be accessed for an incomplete apply")

    with pytest.raises(RuntimeError, match="incomplete"):
        seed.run(NoDatabase(), apply=True)


def test_public_apply_idempotent_no_offers_and_ledger_source(db, public_data):
    first = seed.run(db, apply=True, public_data=public_data)
    assert first["counts"]["seed_variants"] == 3
    assert first["after"]["variants"] == 3
    second = seed.run(db, apply=True, public_data=public_data)
    assert second["counts"]["seed_variants"] == 0
    assert second["rejected"]["already_in_catalog"] == 3
    assert second["after"]["variants"] == 3
    with Session(db) as session:
        for model, expected in ((Brand, 2), (Fragrance, 3), (ProductVariant, 3), (Offer, 0)):
            assert session.scalar(select(func.count()).select_from(model)) == expected
        gtins = session.scalars(select(ProductVariantGtin)).all()
        assert len(gtins) == 1
        assert gtins[0].gtin == GTIN
        assert gtins[0].verification_status == "pending"
        assert gtins[0].source == "catalog_tier_a_seed"
        ledger = session.execute(
            text("SELECT kind, detail FROM automation_ledger ORDER BY id")
        ).all()
    assert len(ledger) == 2
    for kind, detail in ledger:
        assert kind == "catalog_tier_a_seed"
        recorded = json.loads(detail)
        assert recorded["source"] == "public_shopify"
        assert recorded["counts"]["cap"] == 200
        assert recorded["proposals_by_retailer"]["orioudh"]["collected"] == 3
        assert recorded["collection"]["perfumemarket"]["complete"] is True
