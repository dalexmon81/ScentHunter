from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.models import Base, Brand, Fragrance, IngestionRaw, LegacyVariantIdMap, ProductVariant, Store
from scripts import catalog_tier_a_offer_readiness as readiness
from app.connectors.shopify_products import Proposal
from app.models import Offer
from app.workers.shopify_daily import run_shopify_daily
from app.workers.shopify_promote import make_promote


NOW = datetime(2026, 12, 14, 18, tzinfo=timezone.utc)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'catalog.sqlite'}"
    writer = create_engine(url)
    Base.metadata.create_all(writer)
    with writer.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE automation_ledger (id INTEGER PRIMARY KEY, kind TEXT, detail JSON, created_at DATETIME)"
        )
        conn.exec_driver_sql("CREATE TABLE automation_state (key TEXT PRIMARY KEY, value JSON)")
    with Session(writer) as session, session.begin():
        brand = Brand(name="French Avenue", slug="french-avenue", normalized_name="french avenue")
        session.add(brand)
        session.flush()
        fragrance = Fragrance(brand_id=brand.id, name="Liquid Brun", slug="liquid-brun")
        session.add(fragrance)
        session.flush()
        variant = ProductVariant(
            fragrance_id=fragrance.id, concentration="EDP", size_ml=100,
            canonical_key="tier-a", is_tester=False, is_refill=False,
            is_gift_set=False, is_mini=False,
        )
        ori = Store(name="Orioudh", slug="orioudh", domain="orioudh.com", status="active")
        pm = Store(name="Perfumemarket", slug="perfumemarket", domain="perfumemarket.eu",
                   status="active", consecutive_failures=2, last_connector_error="http_status=429")
        session.add_all([variant, ori, pm])
        session.flush()
        session.add(LegacyVariantIdMap(legacy_variant_id="VAR-ARAB-example", product_variant_id=variant.id))
        payload = {"brand": "French Avenue", "fragrance": "Liquid Brun",
                   "title": "French Avenue Liquid Brun EDP 100 ml",
                   "concentration": "EDP", "size_ml": 100}
        session.add_all([
            IngestionRaw(store_id=ori.id, raw_payload=payload, status="pending", created_at=NOW),
            IngestionRaw(store_id=pm.id, raw_payload=payload, status="pending", created_at=NOW),
            IngestionRaw(store_id=ori.id, raw_payload={**payload, "fragrance": "Unknown"},
                         status="pending", created_at=NOW - timedelta(hours=25)),
        ])
    monkeypatch.setenv("SCENTHUNTER_CATALOG_DATABASE_URL", url)
    monkeypatch.delenv("SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL", raising=False)
    reader = readiness._read_only_engine()
    yield writer, reader
    reader.dispose()
    writer.dispose()


def test_read_only_reports_tier_a_matches_health_and_missing_evidence(catalog):
    writer, reader = catalog
    statements = []
    def trace(conn, cursor, statement, params, context, many):
        statements.append(statement.strip().upper())
    event.listen(reader, "before_cursor_execute", trace)
    try:
        result = readiness.run(reader, now=NOW)
        repeat = readiness.run(reader, now=NOW)
    finally:
        event.remove(reader, "before_cursor_execute", trace)
    assert result == repeat
    assert result["before"] == result["after"]
    assert result["staged_total"] == result["examined"] == 3
    assert result["by_store"]["orioudh"]["tier_a_exact_matches"] == 1
    assert result["by_store"]["perfumemarket"]["tier_a_exact_matches"] == 1
    assert result["blocked_by"]["http_429"] == 1
    assert result["blocked_by"]["staged_stale_or_future"] == 1
    assert result["blocked_by"]["no_canonical_variant_match"] == 1
    assert result["blocked_by"]["shopify_capture_provenance_unverified"] == 3
    assert all(value["promoted"] == 0 for value in result["by_store"].values())
    assert not any(s.startswith(("INSERT ", "UPDATE ", "DELETE ")) for s in statements)
    with Session(writer) as session:
        assert all(row.status == "pending" for row in session.scalars(select(IngestionRaw)))


def test_read_only_cap_and_quarantine(catalog):
    writer, reader = catalog
    with Session(writer) as session, session.begin():
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        store.status = "quarantined"
        store.quarantined_at = NOW
    report = readiness.run(reader, cap=2, now=NOW)
    assert report["examined"] == 2 and report["not_examined_due_to_cap"] == 1
    assert report["blocked_by"]["quarantined"] == 1
    assert report["blocked_by"]["http_429"] == 1
    with pytest.raises(ValueError):
        readiness.run(reader, cap=201, now=NOW)
    with pytest.raises(ValueError):
        readiness.run(reader, cap=0, now=NOW)


def test_next_permitted_orioudh_cycle_matches_seeded_variant(catalog):
    writer, _ = catalog
    factory = sessionmaker(bind=writer)
    state = {"last_fetch_at": NOW}
    collected = []

    def cycle(now):
        def collect(*args, **kwargs):
            collected.append(now)
            proposal = Proposal(
                retailer="orioudh", variant_id=123,
                title="French Avenue Liquid Brun EDP 100 ml", vendor="French Avenue",
                price_eur=Decimal("31.85"), available=True, size_ml=100,
                concentration="EDP", url="https://orioudh.com/products/liquid-brun?variant=123",
                captured_at=now, sku="LB",
            )
            return SimpleNamespace(
                proposals=[proposal], rejected=[], pages_fetched=1,
                products_seen=1, complete=True, stop_reason=None, cooldown_until=None,
            )
        return run_shopify_daily(
            retailer="orioudh", enabled=True, state=state,
            fetch_page=lambda _: pytest.fail("unexpected network"),
            currency_evidence=None, robots_checked_at=NOW, terms_checked_at=NOW,
            promote=make_promote(factory, now=now), now=now, collect=collect,
        )

    assert cycle(NOW + timedelta(hours=19))["skipped"] == "too_soon_1x_day"
    assert not collected
    assert cycle(NOW + timedelta(hours=20))["promoted"] == 1
    assert cycle(NOW + timedelta(hours=20, minutes=1))["skipped"] == "too_soon_1x_day"
    with Session(writer) as session:
        assert len(session.scalars(select(Offer)).all()) == 1


def test_perfumemarket_429_and_quarantine_block_promotion(catalog):
    writer, _ = catalog
    proposal = Proposal(
        retailer="perfumemarket", variant_id=123,
        title="French Avenue Liquid Brun EDP 100 ml", vendor="French Avenue",
        price_eur=Decimal("31.85"), available=True, size_ml=100, concentration="EDP",
        url="https://perfumemarket.eu/products/liquid-brun?variant=123",
        captured_at=NOW, sku="LB",
    )
    reasons = {}
    promote = make_promote(
        sessionmaker(bind=writer), now=NOW, reasons=reasons,
        retailer="perfumemarket", host="perfumemarket.eu",
    )
    assert not promote(proposal)
    assert reasons["connector_health_not_clear"] == 1
    with Session(writer) as session, session.begin():
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        store.status = "quarantined"
        store.quarantined_at = NOW
    assert not promote(proposal)
    assert reasons["store_not_active"] == 1
    with Session(writer) as session:
        assert session.scalars(select(Offer)).all() == []
