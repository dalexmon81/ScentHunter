from __future__ import annotations

from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.scenthunter_next_engine import runtime
from backend.scenthunter_next_engine.next_engine_service import NextEngineService


def test_runtime_stays_unmounted_without_second_opt_in(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "0")
    app = FastAPI()

    assert runtime.mount_next_engine(app) is False
    assert not any(route.path == "/next-engine/preview" for route in app.routes)


def test_preview_rejects_missing_retailer_and_non_list_records(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    app = FastAPI()
    assert runtime.mount_next_engine(app) is True
    client = TestClient(app)

    missing_retailer = client.post(
        "/next-engine/preview",
        json={"records": [{"name": "Example"}]},
    )
    assert missing_retailer.status_code == 422

    non_list_records = client.post(
        "/next-engine/preview",
        json={"retailer": "example-shop", "records": {"name": "Example"}},
    )
    assert non_list_records.status_code == 422


def test_preview_rejects_batches_over_limit(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    app = FastAPI()
    assert runtime.mount_next_engine(app) is True
    client = TestClient(app)

    response = client.post(
        "/next-engine/preview",
        json={"retailer": "example-shop", "records": [{}] * 101},
    )
    assert response.status_code == 413


def test_preview_returns_read_only_service_results(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    app = FastAPI()

    class FakeProduct:
        brand = "Example Brand"
        name = "Example Fragrance"

    class FakeOffer:
        retailer = "example-shop"
        price = None
        currency = "EUR"
        availability = None
        product_url = None
        raw_name = "Example Fragrance"
        brand_raw = "Example Brand"
        size_ml = 50

    class FakeGroup:
        canonical_product_id = "prod-real-1"
        canonical_variant_id = "var-real-1"
        offers = (FakeOffer(),)

    class FakeMatch:
        offer = FakeOffer()
        status = type("Status", (), {"value": "unresolved"})()
        reason = "not_confident"
        candidate_product_ids = ()

    class FakeResult:
        groups = (FakeGroup(),)
        unresolved = (FakeMatch(),)
        ambiguous = ()
        rejected_rows = ()
        normalized_offer_count = 1
        matched_offer_count = 1

    class FakeCatalog:
        def get(self, product_id):
            assert product_id == "prod-real-1"
            return FakeProduct()

    class FakeService:
        catalog = FakeCatalog()

        def process_records(self, records, *, retailer):
            assert retailer == "example-shop"
            assert records == [{"name": "Example Fragrance"}]
            return FakeResult()

    monkeypatch.setattr(
        runtime.NextEngineService,
        "from_catalog_file",
        staticmethod(lambda path: FakeService()),
    )

    assert runtime.mount_next_engine(app) is True
    client = TestClient(app)
    response = client.post(
        "/next-engine/preview",
        json={
            "retailer": "example-shop",
            "records": [{"name": "Example Fragrance"}],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["mode"] == "read-only-preview"
    assert data["catalog_modified"] is False
    assert data["database_accessed"] is False
    assert data["matched_offer_count"] == 1
    assert data["groups"][0]["canonical_variant_id"] == "var-real-1"
    assert data["unresolved"][0]["status"] == "unresolved"


def test_preview_endpoint_against_real_catalog_is_read_only(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    root = Path(runtime.__file__).resolve().parents[2]
    catalog_path = root / "backend" / "product_catalog.json"
    service = NextEngineService.from_catalog_file(catalog_path)

    candidates = [
        (product, variant)
        for product in service.catalog.all_products()
        for variant in product.variants
        if variant.size_ml is not None
    ]
    assert candidates, "Real catalog must contain at least one explicit size variant"
    product, variant = candidates[0]

    app = FastAPI()
    assert runtime.mount_next_engine(app) is True
    client = TestClient(app)
    response = client.post(
        "/next-engine/preview",
        json={
            "retailer": "runtime-preview-test",
            "records": [
                {
                    "name": product.name,
                    "brand": product.brand,
                    "size_ml": variant.size_ml,
                    "price": "19.99",
                    "currency": "EUR",
                    "url": "https://preview-test.invalid/synthetic-offer",
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "read-only-preview"
    assert data["catalog_modified"] is False
    assert data["database_accessed"] is False
    assert data["input_count"] == 1
    assert data["normalized_offer_count"] == 1
    assert data["matched_offer_count"] == 1
    assert data["unresolved"] == []
    assert data["ambiguous"] == []
    assert data["rejected_rows"] == []
    assert len(data["groups"]) == 1
    group = data["groups"][0]
    assert group["canonical_product_id"] == product.product_id
    assert group["canonical_variant_id"] == variant.variant_id
    assert group["offers"][0]["price"] == "19.99"
    assert group["offers"][0]["retailer"] == "runtime-preview-test"



def test_search_shadow_uses_read_only_local_query_and_preserves_normal_search(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    app = FastAPI()
    calls = []

    def fake_search(query, *, per_store):
        calls.append((query, per_store))
        return [
            {
                "store": "deloox",
                "name": "Example Fragrance 50 ml",
                "brand": "Example Brand",
                "size_ml": 50,
                "price_num": 29.95,
                "currency": "EUR",
                "availability": "in_stock",
                "url": "https://shop.invalid/example",
                "sku": "SKU-1",
                "image": "https://shop.invalid/example.jpg",
            },
            {"store": "", "name": "row without retailer"},
        ]

    class FakeService:
        catalog = SimpleNamespace(get=lambda product_id: None)

        def process_records(self, records, *, retailer):
            assert retailer == "deloox"
            assert records == [{
                "name": "Example Fragrance 50 ml",
                "brand": "Example Brand",
                "size_ml": 50,
                "price": 29.95,
                "currency": "EUR",
                "availability": "in_stock",
                "url": "https://shop.invalid/example",
                "sku": "SKU-1",
                "image": "https://shop.invalid/example.jpg",
            }]
            return SimpleNamespace(
                groups=(),
                normalized_offer_count=1,
                matched_offer_count=0,
                unresolved=(),
                ambiguous=(),
                rejected_rows=(),
            )

    monkeypatch.setitem(
        sys.modules,
        "catalog_engine",
        SimpleNamespace(_search_local_impl=fake_search),
    )
    monkeypatch.setattr(
        runtime.NextEngineService,
        "from_catalog_file",
        staticmethod(lambda path: FakeService()),
    )

    assert runtime.mount_next_engine(app) is True
    client = TestClient(app)
    response = client.get("/next-engine/search-shadow", params={"q": "Example Fragrance", "limit": 10})

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "read-only-shadow"
    assert data["database_accessed"] is True
    assert data["database_mutated"] is False
    assert data["catalog_modified"] is False
    assert data["candidate_count"] == 1
    assert data["retailer_count"] == 1
    assert calls == [("Example Fragrance", 10)]
    assert "normal /search behavior is unchanged" in data["note"]


def test_search_shadow_rejects_empty_query(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    app = FastAPI()
    assert runtime.mount_next_engine(app) is True
    response = TestClient(app).get("/next-engine/search-shadow", params={"q": "   "})
    assert response.status_code == 422

def test_shadow_compare_route_runs_both_adapters_read_only(monkeypatch):
    monkeypatch.setenv("SCENTHUNTER_NEXT_PREVIEW_ENABLED", "1")
    calls = []

    legacy_row = {
        "store": "Deloox BE",
        "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior",
        "size_ml": 100,
        "price": "79.95",
        "currency": "EUR",
        "availability": "in_stock",
        "url": "https://shop.invalid/dior-sauvage-100",
        "shipping_cost": "4.95",
        "sku": "deloox-sauvage-100",
    }

    def legacy_search(query, *, per_store):
        calls.append(("legacy_search", query, per_store))
        return [legacy_row]

    def legacy_match(row, query):
        calls.append(("legacy_match", query))
        return {
            "canonical_name": "Sauvage",
            "canonical_brand": "Dior",
            "catalog_id": "legacy-product-1",
            "product_identity": "legacy-product-1",
            "variant_id": "legacy-product-1:100",
            "size_ml": 100,
        }

    catalog_module = ModuleType("app.api.catalog_search")

    def postgres_search(query):
        calls.append(("postgres_search", query))
        return {
            "results": [{
                "brand": "Dior",
                "name": "Sauvage Eau de Parfum",
                "canonical_name": "Sauvage",
                "canonical_product_id": "fragrance-1",
                "concentration": "eau de parfum",
                "concentration_group_key": "eau de parfum|0|0|0|0",
                "formats": [{"size_ml": 100, "variant_id": "variant-100"}],
                "variant_ids": ["variant-100"],
                "offers": [{
                    "store": "Deloox BE",
                    "url": "https://shop.invalid/dior-sauvage-100",
                    "product_url": "https://shop.invalid/dior-sauvage-100",
                    "price": "79.95",
                    "currency": "EUR",
                    "availability": "in_stock",
                    "size_ml": 100,
                    "variant_id": "variant-100",
                    "shipping_cost": "4.95",
                }],
            }]
        }

    catalog_module.catalog_search = postgres_search
    monkeypatch.setitem(
        sys.modules,
        "catalog_engine",
        SimpleNamespace(_search_local_impl=legacy_search),
    )
    monkeypatch.setitem(
        sys.modules,
        "main",
        SimpleNamespace(_resolve_offer_identity=legacy_match),
    )
    monkeypatch.setitem(sys.modules, "app.api.catalog_search", catalog_module)

    app = FastAPI()
    assert runtime.mount_next_engine(app) is True
    response = TestClient(app).get(
        "/next-engine/search-shadow-compare",
        params={"q": "Dior Sauvage", "limit": 10},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "read-only-live-shadow-capture"
    assert data["comparable"] is True
    assert data["comparison"]["exact_parity"] is True
    assert data["comparison"]["legacy_offer_count"] == 1
    assert data["comparison"]["catalog_offer_count"] == 1
    assert data["snapshot_persisted"] is False
    assert data["database_mutated"] is False
    assert data["retailer_requests"] == 0
    assert data["scraping_started"] is False
    assert data["workers_started"] is False
    assert calls == [
        ("legacy_search", "Dior Sauvage", 10),
        ("legacy_match", "Dior Sauvage"),
        ("postgres_search", "Dior Sauvage"),
    ]

