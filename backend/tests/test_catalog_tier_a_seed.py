import argparse
import json
import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.models import (
    Base, Brand, BrandAlias, Fragrance, IngestionRaw, LegacyProductIdMap,
    LegacyVariantIdMap, Offer, ProductVariant, ProductVariantGtin, Store,
)
from scripts import catalog_tier_a_seed as seed


@pytest.fixture(autouse=True)
def staged_planner(monkeypatch):
    """Keep the original staged fixtures exercising the shared safety planner."""
    plan = seed._plan
    collection = {retailer: {"complete": True}
                  for retailer in ("orioudh", "perfumemarket")}
    monkeypatch.setattr(seed, "collect_public_proposals", lambda: ({}, collection))
    monkeypatch.setattr(seed, "_plan", lambda session, cap, _public: plan(session, cap))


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


def payload(name="Liquid Brun", **extra):
    return {
        "brand": "French Avenue", "title": f"French Avenue {name} EDP 100 ml",
        "fragrance": name, "concentration": "EDP", "size_ml": 100,
        "sku": "6290360375694", "product_url": f"https://shop.example/{name.replace(' ', '-')}",
        **extra,
    }


def stage(db, rows):
    with Session(db) as session, session.begin():
        stores = {}
        for slug, raw in rows:
            if slug not in stores:
                stores[slug] = session.scalar(select(Store).where(Store.slug == slug))
                if stores[slug] is None:
                    stores[slug] = Store(name=slug, slug=slug, currency="EUR")
                    session.add(stores[slug])
                    session.flush()
            session.add(IngestionRaw(store_id=stores[slug].id, raw_payload=raw, status="pending"))


def pair(name="Liquid Brun"):
    return [("orioudh", payload(name)), ("parfumcity", payload(name))]


def dry(db, cap=200):
    with db.connect() as conn:
        conn.exec_driver_sql("PRAGMA query_only = ON")
    try:
        return seed.run(db, cap=cap)
    finally:
        with db.connect() as conn:
            conn.exec_driver_sql("PRAGMA query_only = OFF")


def scalar(db, model):
    with Session(db) as session:
        return session.scalar(select(func.count()).select_from(model))


def test_real_staging_dry_run_and_apply_are_idempotent(db):
    stage(db, pair() + [
        ("perfumemarket", payload("Missing Type")),
        ("orioudh", payload("Single Store")),
    ])
    before = dry(db)
    assert before["counts"]["proposals"] == 4
    assert before["counts"]["seed_variants"] == 1
    assert before["rejected"]["perfumemarket_missing_or_non_perfume_type"] == 1
    assert before["review_queue"][0]["reason"] == "single_retailer_no_gtin"
    assert before["additions"]["variants"][0]["gtins"] == []
    assert before["before"] == before["after"]
    assert scalar(db, Brand) == 0
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM automation_ledger")) == 0

    applied = seed.run(db, apply=True)
    assert applied["after"]["variants"] == 1
    assert applied["after"]["pending"] == 4
    again = seed.run(db, apply=True)
    assert again["counts"]["seed_variants"] == 0
    assert again["rejected"]["already_in_catalog"] == 1
    assert scalar(db, Brand) == scalar(db, Fragrance) == scalar(db, ProductVariant) == 1
    assert scalar(db, LegacyProductIdMap) == scalar(db, LegacyVariantIdMap) == 1
    assert scalar(db, Offer) == 0
    with Session(db) as session:
        variant = session.scalar(select(ProductVariant))
        assert all(getattr(variant, field) is False for field in seed.FLAGS)
        assert variant.gtin is None
        ledger = session.execute(text("SELECT detail FROM automation_ledger ORDER BY id")).all()
        assert len(ledger) == 2
        assert json.loads(ledger[0].detail)["counts"]["cap"] == 200


def test_explicit_gtin_only_and_product_type_never_inferred(db):
    stage(db, [
        ("perfumemarket", payload(product_type="Perfume", gtin="6290360375694")),
        ("orioudh", payload("Other", gtin="6290360375694")),
        ("perfumemarket", payload("No Type", gtin="6290360375694")),
        ("perfumemarket", payload("SKU Only", product_type="Perfume")),
    ])
    result = seed.run(db, apply=True)
    assert result["counts"]["seed_variants"] == 1
    assert result["rejected"]["gtin_untrusted_retailer"] == 1
    assert result["rejected"]["perfumemarket_missing_or_non_perfume_type"] == 1
    assert result["review_queue"][0]["reason"] == "single_retailer_no_gtin"
    with Session(db) as session:
        assert session.scalar(select(ProductVariant)).gtin == "6290360375694"
        assert session.scalar(select(ProductVariantGtin)).verification_status == "pending"


def test_dry_run_reports_padded_gtin_collision_and_apply_rolls_back(db):
    stage(db, [
        ("perfumemarket", payload("Alpha", product_type="Perfume", gtin="6290360375694")),
        ("perfumemarket", payload("Beta", product_type="Perfume", gtin="06290360375694")),
        ("orioudh", payload("Alpha")),
        *pair("Safe"),
    ])
    report = dry(db)
    assert report["rejected"]["gtin_conflict"] == 2
    assert report["counts"]["proposals"] == 5
    assert report["counts"]["identities"] == 3
    assert report["counts"]["review"] == 2
    assert {item["fragrance"] for item in report["review_queue"]} == {"Alpha", "Beta"}
    assert {item["reason"] for item in report["review_queue"]} == {"gtin_conflict"}
    assert {item["canonical_name"] for item in report["additions"]["products"]} == {"Safe"}
    assert {tuple(item["gtins"]) for item in report["review_queue"]} == {
        ("6290360375694",), ("06290360375694",),
    }
    assert len(report["additions"]["variants"]) == 1
    with pytest.raises(RuntimeError, match="conflicting staged GTIN"):
        seed.run(db, apply=True)
    assert scalar(db, Brand) == scalar(db, Fragrance) == scalar(db, ProductVariant) == 0
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM automation_ledger")) == 0


def test_dry_run_reports_multiple_gtins_even_for_existing_variant(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(f)
        session.flush()
        session.add(ProductVariant(
            fragrance_id=f.id, concentration="EDP", size_ml=100,
            canonical_key="existing", gtin="6290360375694", **dict.fromkeys(seed.FLAGS, False),
        ))
    stage(db, [
        ("perfumemarket", payload(product_type="Perfume", gtin="6290360375694")),
        ("perfumemarket", payload(product_type="Perfume", gtin="4006381333931")),
        ("orioudh", payload()),
    ])
    report = dry(db)
    assert report["rejected"]["identity_multiple_gtins"] == 1
    assert report["counts"]["identities"] == report["counts"]["review"] == 1
    assert report["counts"]["seed_variants"] == 0
    assert report["review_queue"][0]["gtins"] == ["4006381333931", "6290360375694"]
    assert report["review_queue"][0]["count"] == 3
    assert report["identity_outcomes"][0]["reason"] == "identity_multiple_gtins"
    with pytest.raises(RuntimeError, match="conflicting staged GTIN"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 1


def test_equivalent_padded_gtins_on_same_identity_are_not_a_conflict(db):
    stage(db, [
        ("perfumemarket", payload(product_type="Perfume", gtin="6290360375694")),
        ("perfumemarket", payload(product_type="Perfume", gtin="06290360375694")),
    ])
    report = dry(db)
    assert report["rejected"] == {}
    assert report["counts"]["seed_variants"] == 1
    assert report["additions"]["variants"][0]["gtins"] == ["6290360375694"]
    assert seed.run(db, apply=True)["counts"]["seed_variants"] == 1
    again = seed.run(db, apply=True)
    assert again["counts"]["seed_variants"] == 0
    assert again["rejected"]["already_in_catalog"] == 1
    assert scalar(db, ProductVariant) == 1


@pytest.mark.parametrize("cap", [0, -1, 201, "x"])
def test_invalid_cap_rejected(cap):
    with pytest.raises(argparse.ArgumentTypeError):
        seed._cap(cap)


@pytest.mark.parametrize("cap", [1, 200])
def test_cap_limits_additions_and_reports_truncation(db, cap):
    stage(db, [row for i in range(201) for row in pair(f"Scent {i:03d}")])
    report = dry(db, cap)
    assert report["counts"]["seed_variants"] == cap
    assert report["counts"]["truncated_over_cap"] == 201 - cap
    assert report["counts"]["cap"] == cap


def test_apply_cap_is_enforced_across_repeated_batches(db):
    stage(db, pair("Alpha") + pair("Beta"))
    first = seed.run(db, cap=1, apply=True)
    assert first["counts"]["truncated_over_cap"] == 1
    assert first["after"]["variants"] == 1
    second = seed.run(db, cap=1, apply=True)
    assert second["after"]["variants"] == 2
    assert second["counts"]["seed_variants"] == 1
    assert seed.run(db, cap=1, apply=True)["counts"]["seed_variants"] == 0


def test_existing_fragrance_without_variants_is_reused(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        session.add(Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun"))
    stage(db, pair())
    report = seed.run(db, apply=True)
    assert report["additions"]["products"] == []
    assert scalar(db, Brand) == scalar(db, Fragrance) == scalar(db, ProductVariant) == 1


def concentration_pair(concentration):
    p = payload(
        title=f"French Avenue Liquid Brun {concentration} 100 ml",
        concentration=concentration,
    )
    return [("orioudh", p), ("parfumcity", p)]


@pytest.mark.parametrize("existing", ["EDP", "EDP Intense"])
def test_distinct_existing_and_new_concentrations_are_idempotent(db, existing):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(f)
        session.flush()
        session.add(ProductVariant(fragrance_id=f.id, concentration=existing,
                                   size_ml=100, canonical_key="existing",
                                   **dict.fromkeys(seed.FLAGS, False)))
    stage(db, concentration_pair("EDP") + concentration_pair("EDP Intense"))
    plan = dry(db)
    expected = "Eau de Parfum Intense" if existing == "EDP" else "Eau de Parfum"
    assert plan["rejected"]["already_in_catalog"] == 1
    assert [v["concentration"] for v in plan["additions"]["variants"]] == [expected]
    report = seed.run(db, apply=True)
    assert report["counts"]["seed_variants"] == 1
    assert report["rejected"]["already_in_catalog"] == 1
    assert scalar(db, ProductVariant) == 2
    again = seed.run(db, apply=True)
    assert again["counts"]["seed_variants"] == 0
    assert again["rejected"]["already_in_catalog"] == 2
    assert scalar(db, ProductVariant) == 2


def test_both_concentrations_already_present_do_not_conflict(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(f)
        session.flush()
        for i, concentration in enumerate(("Eau de Parfum", "Eau de Parfum Intense")):
            session.add(ProductVariant(
                fragrance_id=f.id, concentration=concentration, size_ml=100,
                canonical_key=f"existing-{i}", **dict.fromkeys(seed.FLAGS, False),
            ))
    stage(db, concentration_pair("EDP") + concentration_pair("EDP Intense"))
    plan = dry(db)
    assert plan["rejected"]["already_in_catalog"] == 2
    assert plan["counts"]["seed_variants"] == 0
    assert seed.run(db, apply=True)["counts"]["seed_variants"] == 0
    assert scalar(db, ProductVariant) == 2


def test_both_new_concentrations_seeded_then_idempotent(db):
    stage(db, concentration_pair("EDP") + concentration_pair("EDP Intense"))
    first = seed.run(db, apply=True)
    assert {v["concentration"] for v in first["additions"]["variants"]} == {
        "Eau de Parfum", "Eau de Parfum Intense",
    }
    assert scalar(db, ProductVariant) == 2
    second = seed.run(db, apply=True)
    assert second["counts"]["seed_variants"] == 0
    assert second["rejected"]["already_in_catalog"] == 2


def test_unrelated_catalog_ambiguities_do_not_block_candidates(db):
    with Session(db) as session, session.begin():
        dior = Brand(name="Dior", slug="dior", normalized_name="dior")
        other_dior = Brand(name="Christian Dior", slug="christian-dior", normalized_name="christian dior")
        french = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add_all([dior, other_dior, french])
        session.flush()
        f = Fragrance(brand_id=french.id, name="Unrelated", slug="unrelated")
        duplicate = Fragrance(brand_id=french.id, name="Unrelated EDP", slug="unrelated-edp")
        session.add_all([f, duplicate])
        session.flush()
        for i in range(2):
            session.add(ProductVariant(
                fragrance_id=f.id, concentration="EDP", size_ml=100,
                canonical_key=f"unrelated-{i}", **dict.fromkeys(seed.FLAGS, False),
            ))
    stage(db, pair())
    plan = dry(db)
    assert plan["counts"]["seed_variants"] == 1
    assert plan["before"] == plan["after"]
    assert seed.run(db, apply=True)["counts"]["seed_variants"] == 1


def test_outside_brand_alias_collision_blocks_affected_candidate(db):
    with Session(db) as session, session.begin():
        french = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        other = Brand(name="Other", slug="other", normalized_name="other")
        session.add_all([french, other])
        session.flush()
        session.add(BrandAlias(brand_id=other.id, alias_text="French Avenue",
                               normalized_alias="french avenue", verification_status="verified"))
    stage(db, pair())
    with pytest.raises(RuntimeError, match="ambiguous brand"):
        dry(db)
    with pytest.raises(RuntimeError, match="ambiguous brand"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 0


def test_ambiguous_matching_variants_still_fail_closed(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(f)
        session.flush()
        for i in range(2):
            session.add(ProductVariant(
                fragrance_id=f.id, concentration="EDP", size_ml=100,
                canonical_key=f"duplicate-{i}", **dict.fromkeys(seed.FLAGS, False),
            ))
    stage(db, pair())
    with pytest.raises(RuntimeError, match="ambiguous variant"):
        dry(db)
    with pytest.raises(RuntimeError, match="ambiguous variant"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 2


def test_outside_allowlist_gtin_collision_still_fails_closed(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="Other", slug="other", normalized_name="other")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Different", slug="different")
        session.add(f)
        session.flush()
        session.add(ProductVariant(
            fragrance_id=f.id, concentration="EDP", size_ml=100,
            canonical_key="outside", gtin="6290360375694",
            **dict.fromkeys(seed.FLAGS, False),
        ))
    stage(db, [("perfumemarket", payload(product_type="Perfume", gtin="6290360375694"))])
    with pytest.raises(RuntimeError, match="GTIN collision"):
        dry(db)
    with pytest.raises(RuntimeError, match="GTIN collision"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 1


def test_incomplete_existing_variant_is_ambiguous(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(f)
        session.flush()
        session.add(ProductVariant(fragrance_id=f.id, concentration=None, size_ml=100,
                                   canonical_key="unknown-flags"))
    stage(db, pair())
    with pytest.raises(RuntimeError, match="ambiguous existing variant"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 1


def test_conflicting_input_fields_are_rejected(db):
    stage(db, [
        ("orioudh", payload(size_ml=50)),
        ("orioudh", payload(fragrance="Other")),
        ("orioudh", payload(title="French Avenue Liquid Brun EDP 50 ml / 100 ml")),
        ("orioudh", payload(concentration="EDT")),
    ])
    report = dry(db)
    assert report["counts"]["seed_variants"] == 0
    assert report["rejected"] == {
        "size_metadata_conflict": 1, "fragrance_metadata_conflict": 1,
        "ambiguous_title_size": 1, "concentration_metadata_conflict": 1,
    }


def test_existing_gtin_collision_fails_closed(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        f = Fragrance(brand_id=brand.id, name="Different", slug="different")
        session.add(f)
        session.flush()
        v = ProductVariant(fragrance_id=f.id, concentration="Eau de Parfum", size_ml=100,
                           canonical_key="existing", **dict.fromkeys(seed.FLAGS, False))
        session.add(v)
        session.flush()
        session.add(ProductVariantGtin(product_variant_id=v.id, gtin="6290360375694",
                                      normalized_gtin="6290360375694", source="test"))
    stage(db, [("perfumemarket", payload(product_type="Perfume", gtin="6290360375694"))])
    with pytest.raises(RuntimeError, match="GTIN collision"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 1
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM automation_ledger")) == 0


def test_ambiguous_normalized_fragrance_aborts(db):
    with Session(db) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        session.add_all([
            Fragrance(brand_id=brand.id, name="Liquid Brun", slug="one"),
            Fragrance(brand_id=brand.id, name="Liquid Brun EDP", slug="two"),
        ])
    stage(db, pair())
    with pytest.raises(RuntimeError, match="ambiguous fragrance"):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 0


def test_map_collision_rolls_back_all_writes(db):
    stage(db, pair("Alpha") + pair("Beta"))
    variant_id = dry(db)["additions"]["variants"][-1]["variant_id"]
    with Session(db) as session, session.begin():
        brand = Brand(name="Other", slug="other", normalized_name="other")
        session.add(brand)
        session.flush()
        fragrance = Fragrance(brand_id=brand.id, name="Other", slug="other")
        session.add(fragrance)
        session.flush()
        variant = ProductVariant(fragrance_id=fragrance.id, canonical_key="other")
        session.add(variant)
        session.flush()
        session.add(LegacyVariantIdMap(legacy_variant_id=variant_id, product_variant_id=variant.id))
    with pytest.raises(Exception):
        seed.run(db, apply=True)
    assert scalar(db, ProductVariant) == 1
    assert scalar(db, Fragrance) == 1
    assert scalar(db, LegacyProductIdMap) == 0
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM automation_ledger")) == 0


def test_read_only_engine_enforces_mode(monkeypatch):
    monkeypatch.setattr(seed, "database_url", lambda: "sqlite:///:memory:")
    engine = seed._read_only_engine()
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA query_only").scalar() == 1
            with pytest.raises(Exception):
                connection.exec_driver_sql("CREATE TABLE forbidden (id INTEGER)")
    finally:
        engine.dispose()


def test_file_sqlite_dry_run_uses_read_only_connection(tmp_path, monkeypatch):
    database = tmp_path / "catalog.sqlite"
    url = f"sqlite:///{database}"
    writer = create_engine(url)
    Base.metadata.create_all(writer)
    with writer.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE automation_ledger (id INTEGER PRIMARY KEY, "
            "kind TEXT NOT NULL, detail JSON NOT NULL)"
        )
    stage(writer, pair())
    monkeypatch.setattr(seed, "database_url", lambda: url)
    reader = seed._read_only_engine()
    try:
        report = seed.run(reader, cap=200)
        assert report["counts"]["seed_variants"] == 1
        assert report["before"] == report["after"]
        with reader.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA query_only").scalar() == 1
            with pytest.raises(OperationalError):
                conn.exec_driver_sql("INSERT INTO automation_ledger (kind, detail) VALUES ('bad', '{}')")
        with writer.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM automation_ledger").scalar() == 0
            assert conn.exec_driver_sql("SELECT count(*) FROM product_variants").scalar() == 0
    finally:
        reader.dispose()
        writer.dispose()


def test_dry_run_refuses_writable_sqlite(db):
    with pytest.raises(RuntimeError, match="read-only mode not enforced"):
        seed.run(db)


@pytest.mark.skipif(not os.environ.get("SCENTHUNTER_TEST_POSTGRES_URL"),
                    reason="requires disposable PostgreSQL")
def test_postgres_dry_run_enforces_readonly_when_session_default_is_off(monkeypatch):
    engine = create_engine(os.environ["SCENTHUNTER_TEST_POSTGRES_URL"],
                           connect_args={"options": "-c default_transaction_read_only=off"})

    def plan(session, cap, _public):
        conn = session.connection()
        assert conn.exec_driver_sql("SHOW default_transaction_read_only").scalar() == "off"
        assert conn.exec_driver_sql("SHOW transaction_read_only").scalar() == "on"
        with pytest.raises(DBAPIError):
            conn.exec_driver_sql("CREATE TEMP TABLE forbidden_seed_write (id integer)")
        return ({"counts": {"cap": cap}, "additions": {}, "review_queue": [], "rejected": {}},)

    monkeypatch.setattr(seed, "_plan", plan)
    try:
        assert seed.run(engine)["counts"]["cap"] == 200
    finally:
        engine.dispose()
