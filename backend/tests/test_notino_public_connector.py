from __future__ import annotations

import asyncio
import os
import unittest
import requests
from unittest.mock import patch

from app.connectors.notino_public import NotinoPublicStorefrontConnector


class FakeScraper:
    BASE_URL = "https://www.notino.fr"

    @staticmethod
    def _allowed_url(url, base):
        return url if url.startswith("https://www.notino.fr/") and "/p-" in url else None

    @staticmethod
    def _normalise_public_offer(item, query):
        normalized = dict(item)
        availability = str(normalized.get("availability") or "").strip().lower()
        if normalized.get("available") is True or availability in {"in stock", "instock", "available"}:
            normalized["availability"] = "in_stock"
        elif normalized.get("available") is False or availability in {"out of stock", "outofstock", "unavailable"}:
            normalized["availability"] = "out_of_stock"
        raw_price = str(normalized.get("price") or "")
        explicit = (
            normalized.get("currency_explicit") is True
            or "€" in raw_price
            or "EUR" in raw_price.upper()
        )
        if not explicit:
            return None
        normalized["currency_explicit"] = True
        normalized.setdefault("currency", "EUR")
        return normalized

    def _search_public(self, query):
        return ([{
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90 €",
            "price_num": 89.90,
            "currency": "EUR",
            "availability": "in_stock",
            "size_ml": 100,
            "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
        }], {"direct": [], "reader": [{"status": 200, "candidates": 1}]})

    @staticmethod
    def _new_session():
        class Session:
            def close(self):
                pass
        return Session()

    @staticmethod
    def _request(session, url):
        class Response:
            text = "<html>direct product page</html>"
        return Response()

    @staticmethod
    def _parse_product(url, html, query):
        return {
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90 €",
            "price_num": 89.90,
            "currency": "EUR",
            "availability": "in stock",
            "available": True,
            "size_ml": 100,
            "url": url,
        }

    @staticmethod
    def _reader_product(session, candidate, query, _allow_variants=True):
        return {
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90 €",
            "price_num": 89.90,
            "currency": "EUR",
            "availability": "in_stock",
            "size_ml": 100,
            "url": candidate["url"],
        }


class NotinoPublicConnectorTests(unittest.TestCase):
    def setUp(self):
        self.connector = NotinoPublicStorefrontConnector(scraper_module=FakeScraper())

    def test_discovery_uses_public_storefront_results_and_url_identity(self):
        with patch.dict(os.environ, {"SCENTHUNTER_DISCOVERY_QUERIES_NOTINO": "Dior Sauvage Eau de Parfum"}):
            rows = asyncio.run(self.connector.discover_products(limit=10))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].external_product_id, rows[0].product_url)
        self.assertEqual(rows[0].raw_payload["source"], "notino_public_storefront")
        self.assertTrue(rows[0].raw_payload["currency_explicit"])
        self.assertIn("observed_at", rows[0].raw_payload)

    def test_fetch_reloads_the_exact_public_product_page(self):
        url = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/"
        record = asyncio.run(self.connector.fetch_product(url))
        self.assertEqual(record["external_product_id"], url)
        parsed = self.connector.parse_raw(record)
        self.assertEqual(parsed["source"], "notino_public_storefront")
        self.assertEqual(parsed["currency"], "EUR")
        self.assertEqual(parsed["availability"], "in_stock")
        self.assertTrue(self.connector.validate_offer(parsed).valid)

    def test_http_429_is_terminal_for_one_discovery_attempt(self):
        class RateLimitedScraper(FakeScraper):
            def _search_public(self, query):
                return ([], {"direct": [{"status": 429}], "reader": [{"status": 429}]})

        connector = NotinoPublicStorefrontConnector(scraper_module=RateLimitedScraper())
        with patch.dict(os.environ, {"SCENTHUNTER_DISCOVERY_QUERIES_NOTINO": "Dior Sauvage"}):
            with self.assertRaisesRegex(ValueError, "notino_public_storefront_http_429"):
                asyncio.run(connector.discover_products(limit=10))

    def test_product_http_429_does_not_fall_back_to_reader(self):
        class RateLimitedProductScraper(FakeScraper):
            def _request(self, session, url):
                error = requests.HTTPError("HTTP 429")
                error.response = type("Response", (), {"status_code": 429})()
                raise error

            def _reader_product(self, session, candidate, query, _allow_variants=True):
                raise AssertionError("Reader fallback must not run after HTTP 429")

        connector = NotinoPublicStorefrontConnector(scraper_module=RateLimitedProductScraper())
        with self.assertRaisesRegex(ValueError, "notino_public_product_http_429"):
            asyncio.run(connector.fetch_product(
                "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/"
            ))

    def test_connector_rejects_price_without_explicit_eur_evidence(self):
        item = {
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "price": "89.90",
            "price_num": 89.90,
            "currency": "EUR",
            "availability": "in_stock",
            "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
        }
        self.assertIsNone(self.connector._to_record(item, "Dior Sauvage Eau de Parfum"))

    def test_connector_rejects_foreign_product_urls(self):
        with self.assertRaises(ValueError):
            asyncio.run(self.connector.fetch_product("https://www.notino.de/dior/sauvage/p-1/"))


if __name__ == "__main__":
    unittest.main()
