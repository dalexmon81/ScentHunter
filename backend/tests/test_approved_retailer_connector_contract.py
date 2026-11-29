from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.connectors.base import STORE_SLUGS if False else ConnectorUnavailable
from app.connectors.legacy_scrapers import (
    STORE_SLUGS,
    LegacyScraperConnector,
    connector_key_for_store_slug,
)


RETAILERS = (
    ("bplatz", "https://en.bplatz.de/products/example"),
    ("deloox", "https://www.deloox.be/produit/123/example.html"),
    ("sabina", "https://www.sabina.com/es/example"),
    ("easycosmetic", "https://www.easycosmetic.de/example.aspx"),
    ("parfumzentrum", "https://www.parfum-zentrum.de/example/"),
)


def product_record(url: str) -> dict:
    return {
        "name": "Example Eau de Parfum 100 ml",
        "brand": "Example",
        "url": url,
        "price_num": "49.90",
        "currency": "EUR",
        "availability": "in_stock",
        "attributes": {
            "size_ml": {"value": 100},
            "concentration": {"value": "Eau de Parfum"},
        },
        "raw_data": {
            "jsonld": {
                "@type": "Product",
                "offers": {
                    "@type": "Offer",
                    "price": "49.90",
                    "priceCurrency": "EUR",
                },
            }
        },
    }


class ApprovedRetailerConnectorContractTests(unittest.IsolatedAsyncioTestCase):
    def test_production_allowlist_contains_exactly_the_five_approved_stores(self):
        self.assertEqual(
            set(STORE_SLUGS),
            {"bplatz", "deloox-be", "sabina-es", "easycosmetic-de", "parfumzentrum-de"},
        )
        self.assertEqual(
            {slug: connector_key_for_store_slug(slug) for slug in STORE_SLUGS},
            {
                "bplatz": "bplatz",
                "deloox-be": "deloox",
                "sabina-es": "sabina",
                "easycosmetic-de": "easycosmetic",
                "parfumzentrum-de": "parfumzentrum",
            },
        )
        for diagnostic_slug in ("orioudh", "parfumcity-nl", "perfumemarket"):
            with self.subTest(slug=diagnostic_slug):
                self.assertIsNone(connector_key_for_store_slug(diagnostic_slug))

    async def test_each_approved_retailer_completes_the_shared_connector_contract(self):
        for store_key, url in RETAILERS:
            with self.subTest(store=store_key):
                record = product_record(url)
                parser = Mock(return_value=record)
                scraper = SimpleNamespace(
                    search_stream=lambda _query, row=record: {
                        "status": "success",
                        "verified": True,
                        "results": [row],
                        "error": None,
                        "details": {},
                    },
                    extract_product_page=parser,
                )
                connector = LegacyScraperConnector(store_key, scraper)
                env_key = f"SCENTHUNTER_DISCOVERY_QUERIES_{store_key.upper()}"
                with patch.dict(os.environ, {env_key: "Example Eau de Parfum"}):
                    discovered = await connector.discover_products(limit=10)

                self.assertEqual(len(discovered), 1)
                self.assertEqual(discovered[0].external_product_id, url)
                self.assertEqual(discovered[0].product_url, url)

                fetched = await connector.fetch_product(discovered[0].external_product_id)
                self.assertEqual(fetched["external_product_id"], url)
                self.assertEqual(fetched["product_url"], url)

                offers = await connector.fetch_offers(url)
                self.assertEqual(len(offers), 1)
                self.assertEqual(offers[0]["url"], url)

                refreshed = await connector.fetch_price_and_stock(url)
                self.assertEqual(refreshed["external_product_id"], url)
                self.assertEqual(refreshed["product_url"], url)
                self.assertEqual(refreshed["price"], "49.90")
                self.assertEqual(refreshed["currency"], "EUR")
                self.assertTrue(refreshed["currency_explicit"])
                self.assertEqual(refreshed["availability"], "in_stock")

                normalized = connector.parse_raw(fetched)
                validation = connector.validate_offer(normalized)
                self.assertTrue(validation.valid, validation.errors)

                expected_kwargs = {
                    "bplatz": {"query": ""},
                    "deloox": {"query": ""},
                    "sabina": {"query": "", "authoritative_search": True},
                    "easycosmetic": {"slug": ""},
                    "parfumzentrum": {"query": ""},
                }[store_key]
                self.assertEqual(parser.call_args.kwargs, expected_kwargs)

    def test_default_currency_and_unknown_stock_are_not_promoted_to_evidence(self):
        connector = LegacyScraperConnector("deloox", SimpleNamespace())
        raw = product_record("https://www.deloox.be/produit/123/example.html")
        raw.pop("raw_data")
        parsed = connector.parse_raw(raw)
        self.assertFalse(parsed["currency_explicit"])

        raw["raw_data"] = {}
        raw["availability"] = "unknown"
        parsed = connector.parse_raw(raw)
        self.assertIsNone(parsed["availability"])
        self.assertIn(
            "availability_not_explicit",
            connector.validate_offer(parsed).errors,
        )

    async def test_missing_operator_query_fails_closed_for_every_approved_retailer(self):
        for store_key, _url in RETAILERS:
            with self.subTest(store=store_key):
                connector = LegacyScraperConnector(
                    store_key,
                    SimpleNamespace(search_stream=lambda _query: {"status": "success", "results": []}),
                )
                env_key = f"SCENTHUNTER_DISCOVERY_QUERIES_{store_key.upper()}"
                with patch.dict(os.environ, {env_key: ""}):
                    with self.assertRaisesRegex(ValueError, env_key):
                        await connector.discover_products()


if __name__ == "__main__":
    unittest.main()
