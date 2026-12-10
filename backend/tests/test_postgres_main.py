from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import postgres_main


def test_postgres_homepage_serves_real_storefront():
    client = TestClient(postgres_main.app, follow_redirects=False)

    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["content-type"].startswith("text/html")
    assert "<title>ScentHunter</title>" in home.text
    assert "/api/catalog/search?q=" in home.text

    alias = client.get("/frontend")
    assert alias.status_code == 307
    assert alias.headers["location"] == "/"

    demo = client.get("/catalog-demo")
    assert demo.status_code == 200
    assert "Ricerca nel catalogo interno" in demo.text
    assert "/api/catalog/status" in demo.text
    assert "/api/catalog/search?q=" in demo.text


def test_postgres_health_endpoint_is_database_independent():
    response = TestClient(postgres_main.app).get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "architecture": "postgresql-catalog-only",
        "public_search": "/api/catalog/search",
    }


def test_readiness_checks_database_connection_and_returns_ready(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    monkeypatch.setattr(postgres_main, "make_engine", lambda: engine)

    response = TestClient(postgres_main.app).get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["database"] == "connected"


def test_readiness_returns_503_without_exposing_database_error(monkeypatch):
    class UnavailableEngine:
        def connect(self):
            raise RuntimeError("postgresql://user:secret@example.invalid/catalog")

        def dispose(self):
            pass

    monkeypatch.setattr(postgres_main, "make_engine", UnavailableEngine)

    response = TestClient(postgres_main.app).get("/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["database"] == "unavailable"
    assert "secret" not in response.text
    assert "example.invalid" not in response.text
