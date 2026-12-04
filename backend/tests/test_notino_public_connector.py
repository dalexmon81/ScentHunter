from __future__ import annotations

import asyncio
import unittest

from app.connectors.base import ConnectorUnavailable
from app.connectors.notino_public import NotinoPublicStorefrontConnector


PRODUCT_URL = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/"


class NotinoPublicStorefrontConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_uses_configured_queries_and_paginates_cached_snapshot(self):
        calls = []

        def search(query):
            calls.append(query)
            return [{
                "product_url": PRODUCT_URL,
                "name": "Dior Sauvage Eau de Parfum",
                "brand": "Dior",
            }]

        connector = NotinoPublicStorefrontConnector(
            queries=("Dior Sauvage", "Chanel Bleu"),
            search_func=search,
            fetch_func=lambda url, query: None,
        )
        first = await connector.discover_products(limit=1)
        second = await connector.discover_products(cursor="1", limit=1)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].external_product_id, PRODUCT_URL)
        self.assertEqual(second, ())
        self.assertEqual(calls, ["Dior Sauvage", "Chanel Bleu"])

    async def test_fetch_parses_explicit_public_offer_and_validates(self):
        record = {
            "external_product_id": PRODUCT_URL,
            "product_url": PRODUCT_URL,
            "url": PRODUCT_URL,
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price_num": 89.90,
            "currency": "EUR",
            "currency_explicit": True,
            "availability": "in stock",
            "available": True,
            "size_ml": 100,
            "concentration": "Eau de Parfum",
            "gtin": "3348901368247",
            "sku": "SAUVAGE100",
            "image": "https://cdn.notino.fr/image.jpg",
            "source": "notino_public_storefront",
            "raw_payload": {"page_sha256": "fixture"},
        }
        connector = NotinoPublicStorefrontConnector(
            queries=("Dior Sauvage",),
            search_func=lambda query: [],
            fetch_func=lambda url, query: record,
        )
        fetched = await connector.fetch_product(PRODUCT_URL)
        parsed = connector.parse_raw(fetched)
        self.assertEqual(parsed["price"], "89.9")
        self.assertEqual(parsed["availability"], "in_stock")
        self.assertEqual(parsed["gtin"], "3348901368247")
        self.assertTrue(connector.validate_offer(parsed).valid)

    async def test_unknown_stock_and_implicit_currency_are_rejected(self):
        connector = NotinoPublicStorefrontConnector(
            queries=("Dior Sauvage",),
            search_func=lambda query: [],
            fetch_func=lambda url, query: None,
        )
        raw = {
            "product_url": PRODUCT_URL,
            "url": PRODUCT_URL,
            "name": "Dior Sauvage",
            "brand": "Dior",
            "price_num": 89.90,
            "currency": "EUR",
            "currency_explicit": False,
            "availability": "unknown",
            "source": "notino_public_storefront",
        }
        parsed = connector.parse_raw(raw)
        validation = connector.validate_offer(parsed)
        self.assertIn("availability_not_explicit", validation.errors)
        self.assertIn("currency_not_explicit", validation.errors)

    async def test_rejects_non_notino_product_urls(self):
        connector = NotinoPublicStorefrontConnector(
            queries=("Dior Sauvage",),
            search_func=lambda query: [],
            fetch_func=lambda url, query: None,
        )
        with self.assertRaises(ValueError):
            await connector.fetch_product("https://example.com/product/123")

    async def test_upstream_block_is_not_retried_or_bypassed(self):
        def blocked(query):
            raise ConnectorUnavailable("Notino public storefront refused the request (HTTP 403)")

        connector = NotinoPublicStorefrontConnector(
            queries=("Dior Sauvage",),
            search_func=blocked,
            fetch_func=lambda url, query: None,
        )
        with self.assertRaises(ConnectorUnavailable):
            await connector.discover_products()


if __name__ == "__main__":
    unittest.main()
