from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import postgres_main
from app.api import operations
from app.models import Base, IngestionRun, Store


def _operations_client(monkeypatch):
    now = datetime.now(timezone.utc)
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE ingestion_queue_jobs (stage TEXT NOT NULL, status TEXT NOT NULL, created_at TIMESTAMP, started_at TIMESTAMP)"
        ))
        connection.execute(text(
            "INSERT INTO ingestion_queue_jobs (stage, status, created_at, started_at) VALUES "
            "('discover', 'queued', :queued_at, NULL), "
            "('fetch', 'running', :running_at, :running_at), "
            "('refresh', 'failed', :failed_at, NULL)",
            {"queued_at": now, "running_at": now, "failed_at": now}
        ))

    with Session(engine) as session:
        approved = Store(
            name="Bplatz", slug="bplatz", domain="bplatz.be",
            country="BE", currency="EUR", status="active",
            last_successful_sync_at=now, consecutive_failures=1,
        )
        diagnostic = Store(
            name="Orioudh", slug="orioudh", domain="orioudh.example",
            country="FR", currency="EUR", status="active",
        )
        session.add_all([approved, diagnostic])
        session.flush()
        session.add(IngestionRun(
            store_id=approved.id, status="completed", started_at=now,
            finished_at=now, products_discovered=4, offers_created=2,
            offers_updated=1, offers_rejected=1,
        ))
        session.commit()

    monkeypatch.setattr(operations, "_session_engine", lambda: engine)
    monkeypatch.setenv("SCENTHUNTER_BASELINE_TOKEN", "operations-test-token")
    return TestClient(postgres_main.app)


def test_operations_summary_requires_auth_before_database_access(monkeypatch):
    client = TestClient(postgres_main.app)
    monkeypatch.setenv("SCENTHUNTER_BASELINE_TOKEN", "operations-test-token")

    assert client.get("/admin/operations/summary").status_code == 401
    assert client.get(
        "/admin/operations/summary",
        headers={"Authorization": "Bearer wrong"},
    ).status_code == 401


def test_operations_summary_returns_aggregate_health_and_excludes_diagnostic_stores(monkeypatch):
    client = _operations_client(monkeypatch)
    response = client.get(
        "/admin/operations/summary",
        headers={"Authorization": "Bearer operations-test-token"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["read_only"] is True
    assert data["catalog"]["brands"] == 0
    assert [row["slug"] for row in data["stores"]] == ["bplatz"]
    assert data["stores"][0]["latest_ingestion_run"]["offers_created"] == 2
    assert data["totals"]["queued_jobs"] == 1
    assert data["totals"]["running_jobs"] == 1
    assert data["totals"]["failed_jobs"] == 1
    assert data["alerts"] == []
    assert data["metrics"]["active_offers_older_than_24h"] == 0
    assert data["metrics"]["oldest_queued_job_age_seconds"] == 0


def test_operations_summary_route_is_registered():
    paths = {route.path for route in postgres_main.app.routes}
    assert "/admin/operations/summary" in paths
