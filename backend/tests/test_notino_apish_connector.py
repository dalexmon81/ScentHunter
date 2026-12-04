from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

from app.connectors.base import ConnectorUnavailable
from app.connectors.notino_apish import NotinoApiShConnector
from app.connectors.notino_provider_freshness import apish_observed_at


class FakeResponse:
    def __init__(self, payload: dict[str, Any]):
        self.payload = payload
    def raise_for_status(self):
        return None
    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
    def get(self, url, params, headers, timeout):
        self.calls.append((url, params, headers, timeout))
        return FakeResponse(self.responses.pop(0))


class NotinoApiShConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_emits_stable_variant_ids_and_page_cursor(self):
        session = FakeSession([{
            "credits_used": 1, "fetched_at": "2026-12-02T10:00:00Z",
            "next_page": 3,
            "items": [{
                "id": "15676518",
                "url": "https://www.notino.fr/dior/sauvage/p-15676518/",
                "images": ["https://cdn.example/image.jpg"],
                "thumbnail_url": "https://cdn.example/thumb.jpg",
                "product_images": ["https://cdn.example/product.jpg"],
                "description": "copyrighted copy",
                "variants": [
                    {
                        "id": str(16000000 + index),
                        "size": f"{index + 1} ml",
                        "images": ["https://cdn.example/variant.jpg"],
                        "mainImage": "https://cdn.example/main.jpg",
                    }
                    for index in range(25)
                ],
            }],
        }])
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=session
        )
        rows = await connector.discover_page(cursor="2", limit=24)
        self.assertEqual(len(rows.items), 25)
        self.assertEqual(rows.items[0].external_product_id, "16000000")
        self.assertEqual(rows.items[-1].external_product_id, "16000024")
        self.assertEqual(rows.next_cursor, "3")
        self.assertTrue(rows.has_more)
        self.assertEqual(session.calls[0][1]["page"], 2)
        self.assertEqual(session.calls[0][1]["country"], "fr")
        self.assertEqual(session.calls[0][1]["fresh"], 1)
        self.assertNotIn("images", rows.items[0].raw_payload["search_item"])
        self.assertNotIn("thumbnail_url", rows.items[0].raw_payload["search_item"])
        self.assertNotIn("product_images", rows.items[0].raw_payload["search_item"])
        self.assertNotIn("description", rows.items[0].raw_payload["search_item"])
        self.assertNotIn("images", rows.items[0].raw_payload["variant_hint"])
        self.assertNotIn("mainImage", rows.items[0].raw_payload["variant_hint"])

    async def test_discovery_uses_variant_url_when_parent_url_is_unusable(self):
        session = FakeSession([{
            "items": [{
                "id": "parent-1",
                "url": "https://notino.fr.evil.example/dior/sauvage/p-12345/",
                "variants": [{
                    "id": "12345",
                    "url": "https://www.notino.fr/dior/sauvage/p-12345/",
                }],
            }],
        }])
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=session
        )
        rows = await connector.discover_page(limit=24)
        self.assertEqual(len(rows.items), 1)
        self.assertEqual(
            rows.items[0].product_url,
            "https://www.notino.fr/dior/sauvage/p-12345/",
        )

    async def test_discovery_rejects_non_advancing_provider_cursor(self):
        session = FakeSession([{"items": [], "next_page": 2}])
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=session
        )
        with self.assertRaises(ConnectorUnavailable):
            await connector.discover_page(cursor="2", limit=24)

    async def test_discovery_page_without_provider_next_page_is_terminal(self):
        session = FakeSession([{"items": []}])
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=session
        )
        page = await connector.discover_page(limit=24)
        self.assertEqual(len(page.items), 0)
        self.assertIsNone(page.next_cursor)
        self.assertFalse(page.has_more)

    async def test_fetch_product_maps_variant_price_gtin_and_stock(self):
        session = FakeSession([{
            "id": "15676518", "is_perfume": True, "name": "Sauvage",
            "brand": "DIOR", "url": "https://www.notino.fr/dior/sauvage/p-15676518/",
            "fetched_at": "2026-12-02T10:00:00Z", "cached": False, "credits_used": 1,
            "variants": [{
                "id": "15676518", "size": "100 ml",
                "url": "https://www.notino.fr/dior/sauvage/p-15676518/",
                "price": {"value": 89.9, "currency": "EUR"},
                "in_stock": True, "ean": "3348901368247",
                "product_code": "CHD-100", "images": ["https://cdn.example/image.jpg"],
                "description": "copyrighted product copy", "reviews": [{"text": "review"}],
            }],
        }])
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=session
        )
        row = await connector.fetch_product("15676518")
        self.assertEqual(row["price"], "89.9")
        self.assertEqual(row["currency"], "EUR")
        self.assertEqual(row["availability"], "in_stock")
        self.assertEqual(row["gtin"], "3348901368247")
        self.assertEqual(row["source"], "api_sh_notino")
        self.assertEqual(row["provider_fetched_at"], "2026-12-02T10:00:00Z")
        self.assertEqual(session.calls[0][1]["fresh"], 1)
        self.assertIsNone(row["source_updated_at"])
        parsed = connector.parse_raw(row)
        self.assertIsNone(parsed["source_updated_at"])
        self.assertEqual(
            parsed["raw_payload"]["provider_fetched_at"],
            "2026-12-02T10:00:00Z",
        )
        self.assertIsNone(row["image_url"])
        self.assertNotIn("images", row["raw_payload"]["variants"][0])
        self.assertNotIn("description", row["raw_payload"])
        self.assertNotIn("reviews", row["raw_payload"]["variants"][0])

    def test_provider_freshness_requires_live_uncached_recent_timestamp(self):
        now = datetime.now(timezone.utc)
        fresh = {
            "source": "api_sh_notino",
            "provider_cached": False,
            "provider_fetched_at": now.isoformat(),
        }
        self.assertEqual(apish_observed_at(fresh), now)
        self.assertIsNone(apish_observed_at({**fresh, "provider_cached": True}))
        self.assertIsNone(apish_observed_at({
            **fresh, "provider_fetched_at": (now - timedelta(minutes=16)).isoformat()
        }))
        self.assertIsNone(apish_observed_at({
            **fresh, "provider_fetched_at": "2026-12-04T12:00:00"
        }))
        self.assertIsNone(apish_observed_at({
            **fresh, "provider_fetched_at": (now + timedelta(minutes=3)).isoformat()
        }))
        self.assertIsNone(apish_observed_at({
            **fresh, "source": "notino_public_storefront"
        }))

    def test_rejects_lookalike_notino_hosts(self):
        from app.connectors.notino_apish import _safe_product_url
        self.assertIsNone(_safe_product_url(
            "https://evilnotino.fr/dior/sauvage/p-12345/", "fr"
        ))
        self.assertIsNone(_safe_product_url(
            "https://notino.fr.evil.example/dior/sauvage/p-12345/", "fr"
        ))
        self.assertEqual(
            _safe_product_url("https://www.notino.fr/dior/sauvage/p-12345/", "fr"),
            "https://www.notino.fr/dior/sauvage/p-12345/",
        )

    def test_missing_credentials_fail_closed_and_query_has_safe_default(self):
        with self.assertRaises(ValueError):
            NotinoApiShConnector(api_key="", discovery_query="parfum")
        connector = NotinoApiShConnector(api_key="test-key", discovery_query="")
        self.assertEqual(connector.discovery_query, "parfum")

    def test_unsupported_market_rejected(self):
        for country in ("lu", "at", "ch", "uk"):
            with self.subTest(country=country), self.assertRaises(ValueError):
                NotinoApiShConnector(
                    country=country, api_key="test-key", discovery_query="parfum"
                )

    def test_page_size_is_bounded_to_api_provider_contract(self):
        connector = NotinoApiShConnector(
            api_key="test-key", discovery_query="parfum", session=FakeSession([])
        )
        with self.assertRaises(ValueError):
            import asyncio
            asyncio.run(connector.discover_products(limit=500))


if __name__ == "__main__":
    unittest.main()
