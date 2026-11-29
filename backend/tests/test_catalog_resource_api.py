from datetime import datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session

import postgres_main
from app.api import catalog_resources
from app.models import Base, Brand, Fragrance, IngestionRaw, MatchAudit, Offer, ProductVariant, Store


def _client_with_catalog(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(catalog_resources, "_session_engine", lambda: engine)

    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        brand = Brand(name="Dior", slug="dior", normalized_name="dior")
        approved_store = Store(
            name="Bplatz", slug="bplatz", domain="bplatz.be",
            country="BE", currency="EUR", status="active",
        )
        diagnostic_store = Store(
            name="Orioudh", slug="orioudh", domain="orioudh.example",
            country="FR", currency="EUR", status="active",
        )
        fragrance = Fragrance(name="Sauvage", slug="sauvage", brand=brand)
        variant = ProductVariant(
            fragrance=fragrance, concentration="Eau de Parfum", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False, is_mini=False,
            canonical_key="v2|dior|sauvage|edp|100|false|false|false|false|standard",
        )
        session.add_all([approved_store, diagnostic_store, fragrance, variant])
        session.flush()

        raw = IngestionRaw(
            store_id=approved_store.id,
            raw_payload={"currency_explicit": True},
            status="promoted",
            product_variant_id=variant.id,
        )
        session.add(raw)
        session.flush()
        offer = Offer(
            ingestion_raw_id=raw.id,
            store_id=approved_store.id,
            product_variant_id=variant.id,
            url="https://bplatz.be/products/sauvage",
            price=Decimal("89.90"),
            currency="EUR",
            availability="in_stock",
            source="bplatz",
            status="active",
            captured_at=now,
        )
        session.add(offer)
        session.flush()
        session.add(MatchAudit(
            offer_id=offer.id,
            product_variant_id=variant.id,
            method="verified_gtin",
            confidence=Decimal("1.000"),
        ))
        session.commit()
        expected_variant_id = str(variant.id)

    return TestClient(postgres_main.app), expected_variant_id


def test_catalog_resource_endpoints_return_canonical_read_only_data(monkeypatch):
    client, variant_id = _client_with_catalog(monkeypatch)

    brands = client.get("/api/brands").json()
    assert brands["count"] == 1
    assert brands["items"][0]["slug"] == "dior"

    products = client.get("/api/products?q=sauvage&brand=dior").json()
    assert products["count"] == 1
    assert products["items"][0]["name"] == "Sauvage"
    assert products["items"][0]["variant_count"] == 1

    stores = client.get("/api/stores").json()
    assert stores["count"] == 1
    assert [row["slug"] for row in stores["items"]] == ["bplatz"]

    offers = client.get("/api/offers", params={"variant_id": variant_id}).json()
    assert offers["count"] == 1
    assert offers["items"][0]["price"] == "89.90"
    assert offers["items"][0]["store_slug"] == "bplatz"


def test_catalog_resource_endpoints_validate_filters_and_pagination(monkeypatch):
    client, _variant_id = _client_with_catalog(monkeypatch)

    assert client.get("/api/offers", params={"variant_id": "not-a-uuid"}).status_code == 422
    assert client.get("/api/brands", params={"limit": 101}).status_code == 422
    assert client.get("/api/products", params={"q": "   "}).status_code == 422


def test_catalog_resource_routes_are_registered():
    paths = {route.path for route in postgres_main.app.routes}
    assert {
        "/api/brands",
        "/api/stores",
        "/api/products",
        "/api/offers",
    }.issubset(paths)
