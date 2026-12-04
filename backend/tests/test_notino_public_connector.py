from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from app.connectors.base import ConnectorUnavailable, DiscoveryPage
from app.connectors.notino_public import NotinoPublicStorefrontConnector
from app.connectors.registry import PersistenceStrategy, build_store_connector, resolve_connector_registration
from scrapers.notino import scraper


def test_supported_fragrance_concentration_classes_are_distinguished():
    cases = {
        "Dior Sauvage Eau de Parfum": "Eau de Parfum",
        "Dior Sauvage Eau de Toilette": "Eau de Toilette",
        "4711 Original Eau de Cologne": "Eau de Cologne",
        "Dior Homme Parfum": "Parfum",
        "Maison Francis Kurkdjian Baccarat Rouge 540 Extrait de Parfum": "Extrait",
    }
    for source, expected in cases.items():
        assert scraper._extract_concentration(source) == expected


def test_notino_registry_uses_direct_connector_and_shared_persistence():
    registration = resolve_connector_registration("notino-fr")
    assert registration.persistence_strategy is PersistenceStrategy.SHARED
    assert isinstance(build_store_connector("notino-fr"), NotinoPublicStorefrontConnector)


def test_discover_page_returns_continuation_only_when_more_products_exist(monkeypatch):
    connector = NotinoPublicStorefrontConnector()
    monkeypatch.setattr(connector, "_queries", lambda: ("Dior Sauvage",))
    rows = [
        {"url": f"https://www.notino.fr/dior/product-{i}/", "name": f"Dior Product {i}", "brand": "Dior"}
        for i in range(3)
    ]
    monkeypatch.setattr(
        connector, "_discover_query",
        lambda query: (rows, {"strategy": "direct-html+jsonld-only", "direct": [{"status": 200}], "reader": [], "sitemap_used": False}),
    )

    page = asyncio.run(connector.discover_page(limit=2))

    assert isinstance(page, DiscoveryPage)
    assert len(page.items) == 2
    assert page.has_more is True
    assert page.next_cursor == "2"
    assert all(item.product_url.startswith("https://www.notino.fr/") for item in page.items)


def test_discovery_fails_closed_when_successful_search_pages_return_no_candidates(monkeypatch):
    connector = NotinoPublicStorefrontConnector()
    monkeypatch.setattr(connector, "_queries", lambda: ("Dior parfum",))
    monkeypatch.setattr(
        connector,
        "_discover_query",
        lambda _query: ([], {
            "strategy": "direct-html+jsonld-only",
            "direct": [{"status": 200}],
            "reader": [],
            "sitemap_used": False,
        }),
    )
    with __import__("pytest").raises(ConnectorUnavailable, match="no product candidates"):
        asyncio.run(connector.discover_products())


def test_direct_fetch_rejects_credentialed_and_nonstandard_port_urls():
    connector = NotinoPublicStorefrontConnector()
    for url in (
        "https://user@www.notino.fr/dior/sauvage/",
        "https://www.notino.fr:444/dior/sauvage/",
    ):
        with __import__("pytest").raises(ValueError):
            connector._fetch_sync(url, {"query": "Dior Sauvage"})


def test_discovery_pages_reuse_one_bounded_snapshot(monkeypatch):
    connector = NotinoPublicStorefrontConnector()
    monkeypatch.setattr(connector, "_queries", lambda: ("Dior parfum", "Chanel parfum"))
    calls = []

    def discover(query):
        calls.append(query)
        brand = query.split()[0]
        rows = [
            {
                "url": f"https://www.notino.fr/{brand.lower()}/product-{index}/",
                "name": f"{brand} Product {index}",
                "brand": brand,
            }
            for index in range(3)
        ]
        return rows, {
            "strategy": "direct-html+jsonld-only",
            "direct": [{"status": 200}],
            "reader": [],
            "sitemap_used": False,
        }

    monkeypatch.setattr(connector, "_discover_query", discover)
    first = asyncio.run(connector.discover_page(limit=2))
    second = asyncio.run(connector.discover_page(cursor="2", limit=2))

    assert len(first.items) == 2
    assert len(second.items) == 2
    assert first.items[0].external_product_id != second.items[0].external_product_id
    assert calls == ["Dior parfum", "Chanel parfum"]


def test_discovery_fails_closed_when_every_search_query_is_unavailable(monkeypatch):
    connector = NotinoPublicStorefrontConnector()
    monkeypatch.setattr(connector, "_queries", lambda: ("Dior parfum",))
    monkeypatch.setattr(
        connector,
        "_discover_query",
        lambda _query: ([], {
            "strategy": "direct-html+jsonld-only",
            "direct": [{"status": 403}],
            "reader": [],
            "sitemap_used": False,
        }),
    )
    with __import__("pytest").raises(ConnectorUnavailable, match="no search query returned HTTP 200"):
        asyncio.run(connector.discover_products())


def test_direct_fetch_uses_product_page_parser_and_preserves_identity_fields(monkeypatch):
    connector = NotinoPublicStorefrontConnector()
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/"
    session = SimpleNamespace(close=lambda: None)

    class Response:
        status_code = 200
        url = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/"
        text = "<html>product page</html>"

    monkeypatch.setattr(scraper, "_new_session", lambda: session)
    monkeypatch.setattr(scraper, "_request", lambda *_args, **_kwargs: Response())
    monkeypatch.setattr(
        scraper, "_parse_product",
        lambda page_url, _html, _query: {
            "url": page_url,
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90 €",
            "price_num": 89.90,
            "currency": "EUR",
            "currency_explicit": True,
            "availability": "in stock",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
            "sku": "SKU-123",
            "gtin": "3348901368247",
        },
    )
    connector._candidates[url] = {
        "url": url, "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior", "query": "Dior Sauvage Eau de Parfum",
    }

    row = connector._fetch_sync(url, connector._candidates[url])

    assert row["source"] == "notino_public_storefront"
    assert row["gtin"] == "3348901368247"
    assert row["sku"] == "SKU-123"
    assert row["currency_explicit"] is True


def test_direct_connector_rejects_incomplete_variant_evidence():
    connector = NotinoPublicStorefrontConnector()
    valid = {
        "product_url": "https://www.notino.fr/dior/sauvage/",
        "price": "89.90",
        "currency": "EUR",
        "currency_explicit": True,
        "availability": "in_stock",
        "size_ml": 100,
        "concentration": "Eau de Parfum",
        "brand": "Dior",
    }
    assert connector.validate_offer(valid).valid
    invalid = {**valid, "currency_explicit": False, "concentration": None, "size_ml": None}
    result = connector.validate_offer(invalid)
    assert result.valid is False
    assert "currency_not_explicit" in result.errors
    assert "concentration_not_explicit" in result.errors
    assert "invalid_or_missing_size" in result.errors

def test_product_page_without_explicit_currency_is_not_publishable():
    import json

    product = {
        "@type": "Product",
        "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": {"name": "Dior"},
        "offers": {
            "@type": "Offer",
            "price": "89.90",
            "availability": "https://schema.org/InStock",
        },
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps(product)
        + '</script><h1>Dior Sauvage Eau de Parfum 100 ml</h1>'
    )
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/",
        html,
        "Dior Sauvage Eau de Parfum",
    ) is None

def test_product_page_rejects_destination_concentration_conflicting_with_requested_variant():
    import json

    product = {
        "@type": "Product",
        "name": "Dior Sauvage 100 ml",
        "brand": {"name": "Dior"},
        "offers": {
            "@type": "Offer",
            "price": "89.90",
            "priceCurrency": "EUR",
            "availability": "https://schema.org/InStock",
        },
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps(product)
        + '</script><h1>Dior Sauvage 100 ml</h1>'
    )
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-toilette/",
        html,
        "Dior Sauvage Eau de Parfum",
    ) is None

def test_notino_worker_factory_uses_direct_connector():
    from unittest.mock import patch

    from app.workers import notino_runtime

    with patch.object(notino_runtime, "_CONNECTOR", None):
        assert isinstance(
            notino_runtime._connector(),
            NotinoPublicStorefrontConnector,
        )

def test_direct_discovery_keeps_403_blocked_without_reader_or_proxy_fallback(monkeypatch):
    import requests

    from scrapers.notino import scraper

    session = type("Session", (), {"close": lambda self: None})()
    monkeypatch.setattr(scraper, "_new_session", lambda: session)
    monkeypatch.setattr(
        scraper, "_search_urls",
        lambda query: ["https://www.notino.fr/search.asp?exps=Dior"],
    )

    def blocked(_session, _url, reader=False):
        assert reader is False
        response = type("Response", (), {"status_code": 403})()
        raise requests.HTTPError("403 Forbidden", response=response)

    monkeypatch.setattr(scraper, "_request", blocked)
    monkeypatch.setattr(
        scraper, "_reader_search",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("proxy fallback is forbidden")),
    )

    rows, diagnostics = NotinoPublicStorefrontConnector._discover_query("Dior Sauvage")

    assert rows == []
    assert diagnostics["direct"][0]["status"] == 403
    assert diagnostics["reader"] == []


def test_direct_fetch_rejects_foreign_product_url_before_network(monkeypatch):
    from scrapers.notino import scraper

    monkeypatch.setattr(
        scraper, "_request",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network must not run")),
    )
    connector = NotinoPublicStorefrontConnector()
    try:
        connector._fetch_sync(
            "https://example.com/dior/sauvage/",
            {"url": "https://example.com/dior/sauvage/", "name": "Dior Sauvage"},
        )
    except ValueError as exc:
        assert "Notino.fr product URL" in str(exc)
    else:
        raise AssertionError("foreign product URL should be rejected")


def test_product_page_uses_destination_url_concentration_when_heading_omits_it():
    import json

    product = {
        "@type": "Product",
        "name": "Dior Sauvage 100 ml",
        "brand": {"name": "Dior"},
        "offers": {
            "@type": "Offer",
            "price": "89.90",
            "priceCurrency": "EUR",
            "availability": "https://schema.org/InStock",
        },
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps(product)
        + '</script><h1>Dior Sauvage 100 ml</h1>'
    )

    result = scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/",
        html,
        "Dior Sauvage Eau de Parfum 100 ml",
    )

    assert result is not None
    assert result["concentration"] == "Eau de Parfum"
