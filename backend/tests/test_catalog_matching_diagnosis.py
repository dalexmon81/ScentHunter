import sys
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from app.models.base import Base
from app.models.catalog import IngestionRaw, Store
from catalog_matching_diagnosis import (
    _read_only_engine, _run_read_only, aggregate_matching_report, shopify_monitor,
)


def test_shopify_monitor_reports_latest_safe_window_and_unknown_legacy_cooldown():
    now = datetime(2026, 12, 14, 18, tzinfo=timezone.utc)
    report = shopify_monitor(
        {"status": "active", "consecutive_failures": 2,
         "last_connector_error": "http_status=429",
         "last_successful_sync_at": "2026-12-14T07:02:31+00:00"},
        {"last_fetch_at": "2026-12-14T12:00:00Z",
         "cooldown_until": "2026-12-14T20:00:00Z"},
        {"skipped": "too_soon_1x_day"}, now=now,
    )
    assert report["http_429"] is True
    assert report["consecutive_failures"] == 2
    assert report["quarantined"] is False
    assert report["shopify_next_fetch_not_before"] == "2026-12-15T08:00:00+00:00"
    assert report["shopify_waiting"] is True
    assert "legacy" in report["retry_note"]
    assert shopify_monitor({}, {}, {}, now=now)["shopify_next_fetch_not_before"] is None


def test_aggregate_matching_report_separates_retailer_and_reason():
    rows = [
        {"store": "easycosmetic-de", "reason": "no_exact", "title": "A",
         "url": "https://example.test/a"},
        {"store": "easycosmetic-de", "reason": "no_exact", "title": "B",
         "url": "https://example.test/b"},
        {"store": "sabina-es", "reason": "incomplete", "title": "C",
         "url": "https://example.test/c"},
        {"store": "sabina-es", "reason": None, "title": "D"},
    ]
    diagnosis = {
        "created_at": "2026-12-14T01:00:00+00:00",
        "detail": {"pending_by_reason": {"easycosmetic-de:no_exact": 2}},
    }
    cycle = {
        "created_at": "2026-12-14T02:00:00+00:00",
        "detail": {"shopify": {
            "orioudh": {"promoted": 3},
            "perfumemarket": {"promoted": 2},
        }},
    }

    report = aggregate_matching_report(
        rows, diagnosis, cycle, examples_per_group=1,
    )

    assert report["staged_pending_total"] == 4
    assert report["staged_by_retailer"]["easycosmetic-de"] == {
        "total": 2, "by_reason": {"no_exact": 2},
    }
    assert report["staged_by_reason"] == {
        "no_exact": 2, "incomplete": 1, "unknown": 1,
    }
    no_exact = next(
        group for group in report["staged_groups"]
        if group["retailer"] == "easycosmetic-de"
        and group["reason"] == "no_exact"
    )
    assert no_exact["count"] == 2
    assert no_exact["examples"] == [{
        "title": "A", "url": "https://example.test/a",
        "external_product_id": None, "updated_at": None,
    }]
    assert report["latest_ledger"]["pending_by_reason"] == {
        "easycosmetic-de:no_exact": 2,
    }
    assert report["latest_ledger"]["shopify_by_retailer"] == {
        "orioudh": {"promoted": 3},
        "perfumemarket": {"promoted": 2},
    }
    assert aggregate_matching_report(
        rows, diagnosis, cycle, examples_per_group=1,
    ) == report


def test_aggregate_matching_report_without_ledger_rows():
    report = aggregate_matching_report([], None, None)
    assert report["staged_pending_total"] == 0
    assert report["staged_by_retailer"] == {}
    assert report["staged_by_reason"] == {}
    assert report["latest_ledger"]["pending_by_reason"] == {}
    assert report["latest_ledger"]["shopify_by_retailer"] == {}


def test_aggregate_matching_report_can_retain_all_targeted_pending_examples():
    rows = [
        {
            "store": "perfumemarket",
            "reason": "canonical_product_has_no_declared_variants",
            "title": f"Product {index}",
            "url": f"https://perfumemarket.eu/products/{index}",
        }
        for index in range(9)
    ]

    report = aggregate_matching_report(
        rows, None, None, examples_per_group=1,
        example_limits={
            ("perfumemarket", "canonical_product_has_no_declared_variants"): 9,
        },
    )

    assert len(report["staged_groups"][0]["examples"]) == 9


def test_sqlite_report_reads_store_and_retailer_ledger_history(tmp_path, monkeypatch):
    database = tmp_path / "catalog.sqlite"
    url = f"sqlite:///{database}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        # Migration 0009 uses BigInteger and explicit IDs work on both dialects.
        connection.execute(text(
            "CREATE TABLE automation_ledger (id BIGINT PRIMARY KEY, "
            "kind VARCHAR(40) NOT NULL, detail JSON NOT NULL, "
            "created_at DATETIME NOT NULL)"
        ))
        connection.execute(text(
            "CREATE TABLE automation_state (key VARCHAR(100) PRIMARY KEY, value JSON)"
        ))
    with Session(engine) as session, session.begin():
        a = Store(name="A", slug="a", status="active", country="IT")
        b = Store(name="B", slug="b", status="inactive", country=None)
        c = Store(name="C", slug="c", status="quarantined", country="DE",
                  quarantined_at=datetime(2026, 12, 1, 13),
                  consecutive_failures=5, last_connector_error="blocked",
                  last_successful_sync_at=datetime(2026, 11, 30, 12))
        session.add_all([a, b, c])
        session.flush()
        session.add_all([
            IngestionRaw(store_id=a.id, raw_payload={"title": "Product"},
                         status="pending", rejection_reason="no_match",
                         external_product_id="p1",
                         updated_at=datetime(2026, 12, 1, 12)),
            IngestionRaw(store_id=b.id, raw_payload={"title": "Ignored"},
                         status="matched"),
        ])
        rows = [
            (1, "diagnosis", {"pending_by_reason": {"a:old": 99}}, "2026-12-01"),
            (2, "diagnosis", {"pending_by_reason": {
                "a:no_match": 2, "b:reason:detail": 1,
            }}, "2026-12-02"),
            (3, "cycle", {"shopify": {
                "enabled": True, "a": {"retailer": "a", "promoted": 1},
                "b": {"retailer": "b", "skipped": "cooldown"},
            }}, "2026-12-03"),
            (4, "cycle", {"shopify": {
                "enabled": True, "a": {"retailer": "a", "promoted": 2},
            }}, "2026-12-04"),
            (5, "cycle", {"shopify": {"enabled": False}}, "2026-12-04"),
        ]
        session.execute(text(
            "INSERT INTO automation_ledger (id, kind, detail, created_at) "
            "VALUES (:id, :kind, :detail, :created_at)"
        ), [
            {"id": id_, "kind": kind, "detail": json.dumps(detail),
             "created_at": created_at}
            for id_, kind, detail, created_at in rows
        ])
    engine.dispose()

    monkeypatch.setenv("SCENTHUNTER_CATALOG_DATABASE_URL", url)
    monkeypatch.delenv("SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL", raising=False)
    reader = _read_only_engine()
    try:
        report = _run_read_only(reader)
        assert report["read_only"] is True
        assert report["stores"] == [
            {"slug": "a", "status": "active", "country": "IT"},
            {"slug": "b", "status": "inactive", "country": None},
            {"slug": "c", "status": "quarantined", "country": "DE"},
        ]
        assert report["connector_health"]["c"] == {
            "quarantined_at": "2026-12-01 13:00:00.000000",
            "last_connector_error": "blocked",
            "consecutive_failures": 5,
            "last_successful_sync_at": "2026-11-30 12:00:00.000000",
        }
        assert report["connector_health"]["a"]["quarantined_at"] is None
        assert report["staged_pending_total"] == 1
        assert report["staged_groups"][0]["examples"][0] == {
            "title": "Product", "url": None, "external_product_id": "p1",
            "updated_at": "2026-12-01 12:00:00.000000",
        }
        ledger = report["latest_ledger"]
        assert ledger["cycle_created_at"] == "2026-12-04"
        assert ledger["shopify_by_retailer"] == {"enabled": False}
        assert ledger["pending_by_reason"] == {
            "a:no_match": 2, "b:reason:detail": 1,
        }
        assert ledger["by_retailer"] == {
            "a": {
                "diagnosis_created_at": "2026-12-02",
                "pending_by_reason": {"no_match": 2},
                "cycle_created_at": "2026-12-04",
                "shopify": {"retailer": "a", "promoted": 2},
            },
            "b": {
                "diagnosis_created_at": "2026-12-02",
                "pending_by_reason": {"reason:detail": 1},
                "cycle_created_at": "2026-12-03",
                "shopify": {"retailer": "b", "skipped": "cooldown"},
            },
            "c": {
                "diagnosis_created_at": "2026-12-02",
                "pending_by_reason": {}, "cycle_created_at": None,
                "shopify": None,
            },
        }
        with reader.connect() as connection:
            with pytest.raises(OperationalError):
                connection.execute(text("UPDATE stores SET status = 'active'"))
    finally:
        reader.dispose()
    with create_engine(url).connect() as connection:
        assert connection.execute(text(
            "SELECT status FROM stores WHERE slug = 'b'"
        )).scalar_one() == "inactive"


def test_sqlite_report_with_empty_ledger(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'empty.sqlite'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE automation_ledger (id BIGINT PRIMARY KEY, "
            "kind VARCHAR(40) NOT NULL, detail JSON NOT NULL, "
            "created_at DATETIME NOT NULL)"
        ))
        connection.execute(text(
            "CREATE TABLE automation_state (key VARCHAR(100) PRIMARY KEY, value JSON)"
        ))
    with Session(engine) as session, session.begin():
        session.add(Store(name="A", slug="a", status="inactive", country="FR"))
    engine.dispose()
    monkeypatch.setenv("SCENTHUNTER_CATALOG_DATABASE_URL", url)
    monkeypatch.delenv("SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL", raising=False)
    reader = _read_only_engine()
    try:
        report = _run_read_only(reader)
        assert report["latest_ledger"]["by_retailer"] == {
            "a": {
                "diagnosis_created_at": None, "pending_by_reason": {},
                "cycle_created_at": None, "shopify": None,
            },
        }
        assert report["staged_pending_total"] == 0
    finally:
        reader.dispose()
