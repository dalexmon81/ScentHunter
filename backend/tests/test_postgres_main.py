from fastapi.testclient import TestClient

import postgres_main


def test_postgres_homepage_redirects_to_catalog_first_demo():
    client = TestClient(postgres_main.app, follow_redirects=False)

    for path in ("/", "/frontend"):
        response = client.get(path)
        assert response.status_code == 307
        assert response.headers["location"] == "/catalog-demo"

    demo = client.get("/catalog-demo")
    assert demo.status_code == 200
    assert "Ricerca nel catalogo interno" in demo.text
    assert "/api/catalog/status" in demo.text
    assert "/api/catalog/search?q=" in demo.text


def test_postgres_health_endpoint_identifies_catalog_first_runtime():
    client = TestClient(postgres_main.app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "architecture": "postgresql-catalog-only",
        "public_search": "/api/catalog/search",
    }


def test_read_only_baseline_is_registered_and_requires_auth_before_database_access(monkeypatch):
    client = TestClient(postgres_main.app)
    paths = {route.path for route in postgres_main.app.routes}
    assert "/admin/phase0/postgres-baseline" in paths
    assert "/api/catalog/search" in paths
    assert "/api/catalog/status" in paths

    monkeypatch.setenv("SCENTHUNTER_BASELINE_TOKEN", "test-only-token")
    missing = client.get("/admin/phase0/postgres-baseline")
    wrong = client.get(
        "/admin/phase0/postgres-baseline",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert missing.status_code == 401
    assert wrong.status_code == 401
