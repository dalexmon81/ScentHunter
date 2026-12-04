from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.connectors.base import ConnectorUnavailable
from app.connectors.legacy_scrapers import (
    LegacyScraperConnector,
    build_legacy_connector,
    connector_key_for_store_slug,
)


class LegacyScraperConnectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scraper = SimpleNamespace(
            search_stream=lambda query, deadline=None: {
                "status": "success",
                "verified": True,
                "results": [
                    {
                        "name": "Example Eau de Parfum 100 ml",
                        "brand": "Example",
                        "url": "https://shop.example/product/123",
                        "price_num": 49.9,
                        "currency": "EUR",
                        "availability": "in_stock",
                        "size_ml": 100,
                        "raw_data": {
                            "jsonld": {
                                "@type": "Product",
                                "offers": {"priceCurrency": "EUR", "price": "49.90"},
                            }
                        },
                    }
                ],
                "error": None,
                "details": {},
            }
        )
        self.connector = LegacyScraperConnector("deloox", self.scraper)

    async def test_only_belgian_deloox_store_resolves_to_connector(self):
        self.assertEqual(connector_key_for_store_slug("deloox-be"), "deloox")
        for slug in ("deloox-com", "deloox-lu", "deloox-nl", "deloox-es"):
            with self.subTest(slug=slug):
                self.assertIsNone(connector_key_for_store_slug(slug))

    async def test_factory_loads_all_existing_retailer_scraper_modules(self):
        for store_key in ("bplatz", "deloox", "sabina", "easycosmetic", "parfumzentrum", "orioudh", "parfumcity"):
            with self.subTest(store_key=store_key):
                connector = build_legacy_connector(store_key)
                self.assertEqual(connector.store_key, store_key)
                self.assertTrue(callable(getattr(connector._scraper, "search_stream", None)))

    async def test_bplatz_discovery_and_refresh_use_product_url_and_explicit_currency(self):
        url = "https://en.bplatz.de/products/liquid-brun-eau-de-parfum-100ml"
        raw = {
            "name": "Liquid Brun Eau de Parfum 100 ml",
            "brand": "French Avenue",
            "url": url,
            "price_num": 24.90,
            "currency": "EUR",
            "currency_explicit": True,
            "availability": "in_stock",
            "size_ml": 100,
            "offer": {"price": 24.90, "currency": "EUR", "currency_explicit": True,
                      "availability": "in_stock"},
            "identity": {"gtin": "54015243419916", "sku": "54015243419916"},
            "attributes": {"size_ml": {"value": 100}, "concentration": {"value": "Eau de Parfum"}},
            "raw_data": {"jsonld": {"offers": {"priceCurrency": "EUR", "price": "24.90"}}},
        }
        scraper = SimpleNamespace(
            search_stream=lambda query: {
                "status": "success", "verified": True, "results": [raw],
                "error": None, "details": {},
            },
            extract_product_page=lambda session, product_url, query: dict(raw),
        )
        connector = LegacyScraperConnector("bplatz", scraper)
        with patch.dict(os.environ, {"SCENTHUNTER_DISCOVERY_QUERIES_BPLATZ": "Liquid Brun"}):
            products = await connector.discover_products(limit=10)
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0].external_product_id, url)
        observation = await connector.fetch_price_and_stock(products[0].external_product_id)
        self.assertEqual(observation["external_product_id"], url)
        self.assertEqual(observation["currency"], "EUR")
        self.assertTrue(observation["currency_explicit"])
        self.assertEqual(observation["availability"], "in_stock")
        self.assertEqual(observation["product_url"], url)

    async def test_discovery_uses_operator_seed_and_stable_product_url(self):
        with patch.dict(os.environ, {
            "SCENTHUNTER_DISCOVERY_QUERIES_DELOOX": "Dior Sauvage;Chanel No 5"
        }):
            products = await self.connector.discover_products(limit=10)
        self.assertEqual(len(products), 1)  # duplicate product URLs across seed queries collapse
        self.assertEqual(products[0].external_product_id, "https://shop.example/product/123")
        self.assertEqual(products[0].product_url, products[0].external_product_id)

    async def test_unverified_partial_discovery_is_not_recorded_as_success(self):
        scraper = SimpleNamespace(
            search_stream=lambda query: {
                "status": "partial",
                "verified": False,
                "results": [],
                "error": None,
                "details": {"reason": "empty_search_not_authoritatively_verified"},
            }
        )
        connector = LegacyScraperConnector("parfumzentrum", scraper)
        with patch.dict(
            os.environ,
            {"SCENTHUNTER_DISCOVERY_QUERIES_PARFUMZENTRUM": "Dior Sauvage"},
        ):
            with self.assertRaisesRegex(ConnectorUnavailable, "not verified"):
                await connector.discover_products()


    async def test_deloox_uses_one_deadline_for_all_seed_queries(self):
        calls = []
        clock = [100.0]

        def search_stream(query, *, deadline=None):
            calls.append((query, deadline))
            clock[0] += 40.0
            return {
                "status": "success",
                "verified": True,
                "results": [],
                "error": None,
                "details": {},
            }

        connector = LegacyScraperConnector("deloox", SimpleNamespace(
            search_stream=search_stream,
            DISCOVERY_TIMEOUT_SECONDS=60,
        ))
        with patch.dict(os.environ, {
            "SCENTHUNTER_DISCOVERY_QUERIES_DELOOX": "Dior Sauvage;Chanel No 5;Guerlain Shalimar"
        }), patch("app.connectors.legacy_scrapers.time.time", side_effect=lambda: clock[0]):
            await connector.discover_products(limit=10)

        self.assertEqual([query for query, _ in calls], ["Dior Sauvage", "Chanel No 5"])
        self.assertEqual([deadline for _, deadline in calls], [160.0, 160.0])

    async def test_discovery_fails_closed_without_operator_seed_queries(self):
        with patch.dict(os.environ, {"SCENTHUNTER_DISCOVERY_QUERIES_DELOOX": ""}):
            with self.assertRaises(ValueError):
                await self.connector.discover_products()

    async def test_parse_raw_preserves_identity_and_explicit_currency_evidence(self):
        raw = {
            "name": "Example Eau de Parfum 100 ml",
            "brand": "Example",
            "url": "https://shop.example/product/123",
            "price_num": 49.9,
            "currency": "EUR",
            "availability": "in_stock",
            "size_ml": 100,
            "raw_data": {
                "jsonld": {"offers": {"priceCurrency": "EUR"}}
            },
        }
        parsed = self.connector.parse_raw(raw)
        self.assertEqual(parsed["price"], "49.9")
        self.assertEqual(parsed["currency"], "EUR")
        self.assertTrue(parsed["currency_explicit"])
        self.assertEqual(parsed["availability"], "in_stock")
        self.assertEqual(parsed["product_url"], raw["url"])
        self.assertEqual(parsed["brand_raw"], "Example")

    async def test_currency_default_is_not_misrepresented_as_explicit(self):
        raw = {
            "name": "Example",
            "url": "https://shop.example/product/123",
            "price_num": 49.9,
            "currency": "EUR",
            "availability": "in_stock",
        }
        parsed = self.connector.parse_raw(raw)
        self.assertFalse(parsed["currency_explicit"])

    async def test_unknown_stock_state_remains_unknown(self):
        parsed = self.connector.parse_raw({
            "name": "Example",
            "url": "https://shop.example/product/123",
            "price_num": 49.9,
            "currency": "EUR",
            "availability": "unknown",
        })
        self.assertIsNone(parsed["availability"])

    async def test_feed_wide_failure_is_classified_for_quarantine(self):
        self.scraper.search_stream = lambda query, deadline=None: {
            "status": "unavailable",
            "verified": False,
            "results": [],
            "error": "HTTP 503",
            "details": {},
        }
        with patch.dict(os.environ, {
            "SCENTHUNTER_DISCOVERY_QUERIES_DELOOX": "Dior Sauvage"
        }):
            from app.connectors.base import ConnectorUnavailable
            with self.assertRaises(ConnectorUnavailable):
                await self.connector.discover_products()


    async def test_orioudh_discovery_and_fetch_preserve_each_shopify_variant(self):
        product_url = "https://orioudh.com/products/liquid-brun"
        variants = []
        for variant_id, sku, price, size in (
            (101, "ORI-101", 31.85, 100),
            (202, "ORI-202", 44.90, 150),
        ):
            variants.append({
                "store": "Orioudh",
                "source": {
                    "source_name": f"Liquid Brun French Avenue {size} ml",
                    "source_brand": "French Avenue",
                    "url": product_url,
                },
                "identity": {
                    "sku": {"value": sku, "source": "shopify_variant"},
                    "store_variant_id": {"value": variant_id, "source": "shopify_variant"},
                },
                "attributes": {
                    "size_ml": {"value": size, "source": "product_source"},
                    "concentration": {"value": "Eau de Parfum", "source": "product_source"},
                },
                "offer": {
                    "price": price, "currency": "EUR", "availability": "in_stock",
                },
                "raw_data": {"product": {}, "variant": {"id": variant_id}},
                "name": f"Liquid Brun French Avenue {size} ml",
                "url": product_url,
                "available": True,
            })

        scraper = SimpleNamespace(
            search_stream=lambda query: {
                "status": "success", "verified": True, "results": variants,
                "error": None, "details": {"count": len(variants)},
            },
            extract_product_page=lambda session, url, query: variants,
        )
        connector = LegacyScraperConnector("orioudh", scraper)
        with patch.dict(os.environ, {
            "SCENTHUNTER_DISCOVERY_QUERIES_ORIOUDH": "Liquid Brun"
        }):
            products = await connector.discover_products(limit=10)

        self.assertEqual(len(products), 2)
        self.assertEqual(
            [item.external_product_id for item in products],
            [
                product_url + "?variant=101",
                product_url + "?variant=202",
            ],
        )
        self.assertTrue(all(item.product_url == product_url for item in products))

        first = await connector.fetch_product(products[0].external_product_id)
        self.assertEqual(
            first["identity"]["store_variant_id"]["value"], 101
        )
        self.assertEqual(first["external_product_id"], product_url + "?variant=101")
        self.assertEqual(first["product_url"], product_url)

        observation = await connector.fetch_price_and_stock(products[0].external_product_id)
        self.assertEqual(observation["price"], "31.85")
        self.assertEqual(observation["currency"], "EUR")
        self.assertEqual(observation["availability"], "in_stock")
        # Shopify product JSON alone does not prove the shop currency. Keep the
        # shared ingestion currency-evidence gate closed until separately sourced.
        self.assertFalse(observation["currency_explicit"])

        # Orioudh is not yet enabled as a scheduled production store.
        self.assertEqual(connector_key_for_store_slug("orioudh"), "orioudh")

    async def test_orioudh_currency_evidence_must_match_exact_price_and_currency(self):
        connector = LegacyScraperConnector("orioudh", SimpleNamespace())
        raw = {
            "name": "Liquid Brun French Avenue 100 ml",
            "url": "https://orioudh.com/products/liquid-brun",
            "offer": {"price": 31.85, "currency": "EUR", "availability": "in_stock"},
            "raw_data": {
                "currency_evidence": {
                    "currency": "EUR",
                    "source": "product_price_display",
                    "displayed_price": "31,85 €",
                    "matched_price": "31.85",
                }
            },
        }
        parsed = connector.parse_raw(raw)
        self.assertTrue(parsed["currency_explicit"])

        wrong_price = dict(raw)
        wrong_price["raw_data"] = {
            "currency_evidence": {
                "currency": "EUR",
                "source": "product_price_display",
                "displayed_price": "44,90 €",
                "matched_price": "44.90",
            }
        }
        self.assertFalse(connector.parse_raw(wrong_price)["currency_explicit"])

        wrong_currency = dict(raw)
        wrong_currency["offer"] = dict(raw["offer"], currency="USD")
        self.assertFalse(connector.parse_raw(wrong_currency)["currency_explicit"])

        untrusted_source = dict(raw)
        untrusted_source["raw_data"] = {
            "currency_evidence": {
                "currency": "EUR",
                "source": "hardcoded_default",
                "displayed_price": "31,85 €",
                "matched_price": "31.85",
            }
        }
        self.assertFalse(connector.parse_raw(untrusted_source)["currency_explicit"])


    async def test_orioudh_variant_fetch_rejects_non_retailer_hosts(self):
        connector = LegacyScraperConnector(
            "orioudh",
            SimpleNamespace(extract_product_page=lambda session, url, query: []),
        )
        with self.assertRaisesRegex(ValueError, "canonical HTTPS retailer host"):
            await connector.fetch_product("https://example.com/products/liquid-brun?variant=101")



    async def test_parfumcity_discovery_and_fetch_preserve_shopify_variant_identity(self):
        product_url = "https://www.parfumcity.nl/products/liquid-brun-french-avenue-100ml"
        variants = []
        for variant_id, sku, price, size in (
            (301, "PC-301", 29.99, 100),
            (302, "PC-302", 39.99, 150),
        ):
            variants.append({
                "store": "ParfumCity",
                "source": {
                    "source_name": f"Liquid Brun French Avenue {size} ml",
                    "source_brand": "French Avenue",
                    "url": product_url,
                },
                "identity": {
                    "sku": {"value": sku, "source": "shopify_variant"},
                    "store_variant_id": {"value": variant_id, "source": "shopify_variant"},
                },
                "attributes": {
                    "size_ml": {"value": size, "source": "product_variant"},
                    "concentration": {"value": "Eau de Parfum", "source": "product_title"},
                },
                "offer": {"price": price, "currency": "EUR", "availability": "out_of_stock"},
                "raw_data": {
                    "currency_evidence": {
                        "currency": "EUR",
                        "source": "product_price_meta",
                        "displayed_price": str(price),
                        "matched_price": str(price),
                    }
                },
                "name": "Liquid Brun French Avenue",
                "brand": "French Avenue",
                "price_num": price,
                "url": product_url,
                "available": False,
            })

        scraper = SimpleNamespace(
            search_stream=lambda query: {
                "status": "success", "verified": True, "results": variants,
                "error": None, "details": {"count": len(variants)},
            },
            extract_product_page=lambda session, url, query: variants,
        )
        connector = LegacyScraperConnector("parfumcity", scraper)
        with patch.dict(os.environ, {
            "SCENTHUNTER_DISCOVERY_QUERIES_PARFUMCITY": "Liquid Brun"
        }):
            products = await connector.discover_products(limit=10)

        self.assertEqual(len(products), 2)
        self.assertEqual(
            [item.external_product_id for item in products],
            [product_url + "?variant=301", product_url + "?variant=302"],
        )
        self.assertTrue(all(item.product_url == product_url for item in products))

        first = await connector.fetch_product(products[0].external_product_id)
        second = await connector.fetch_product(products[1].external_product_id)
        self.assertEqual(first["identity"]["store_variant_id"]["value"], 301)
        self.assertEqual(second["identity"]["store_variant_id"]["value"], 302)
        self.assertEqual(first["external_product_id"], product_url + "?variant=301")
        self.assertEqual(first["product_url"], product_url)
        parsed = connector.parse_raw(first)
        self.assertEqual(parsed["price"], "29.99")
        self.assertEqual(parsed["currency"], "EUR")
        self.assertTrue(parsed["currency_explicit"])
        self.assertEqual(parsed["availability"], "out_of_stock")

    async def test_sabina_fetch_offers_expands_explicit_size_variants(self):
        product_url = "https://www.sabina.com/en/perfume/123-example"
        parent = {
            "store": "Sabina",
            "source": {"url": product_url, "name": "Example Eau de Parfum"},
            "identity": {
                "store_product_id": {"value": "123", "source": "product_url"},
                "sku": {"value": "PARENT-SKU", "source": "product_page"},
                "gtin": {"value": "PARENT-GTIN", "source": "product_page"},
            },
            "sku": "PARENT-SKU",
            "gtin": "PARENT-GTIN",
            "attributes": {
                "size_ml": {"value": 100, "source": "page_title"},
                "concentration": {"value": "Eau de Parfum", "source": "page_title"},
            },
            "offer": {"price": 79.90, "currency": "EUR", "availability": "in_stock"},
            "raw_data": {"jsonld": {"offers": {"priceCurrency": "EUR"}}},
            "variants": [
                {
                    "size_ml": 50, "price_num": 49.90, "currency": "EUR",
                    "availability": "in_stock", "sku": "SAB-50",
                    "url": product_url + "#/25-tama_o-50_ml",
                },
                {
                    "size_ml": 100, "price_num": 79.90, "currency": "EUR",
                    "availability": "out_of_stock", "sku": "SAB-100",
                    "url": product_url + "#/26-tama_o-100_ml",
                },
            ],
            "name": "Example Eau de Parfum",
            "brand": "Example",
            "url": product_url,
        }
        connector = LegacyScraperConnector(
            "sabina",
            SimpleNamespace(
                extract_product_page=lambda session, url, query, authoritative_search: dict(parent)
            ),
        )

        offers = await connector.fetch_offers(product_url)
        self.assertEqual(len(offers), 2)
        self.assertEqual(
            [item["external_product_id"] for item in offers],
            [item["url"] for item in parent["variants"]],
        )
        first = connector.parse_raw(offers[0])
        second = connector.parse_raw(offers[1])
        self.assertEqual(first["size_ml"], 50)
        self.assertEqual(first["price"], "49.9")
        self.assertEqual(first["sku"], "SAB-50")
        self.assertIsNone(first["gtin"])
        self.assertNotIn("gtin", first["raw_payload"]["identity"])
        self.assertEqual(first["availability"], "in_stock")
        self.assertEqual(second["size_ml"], 100)
        self.assertEqual(second["price"], "79.9")
        self.assertEqual(second["sku"], "SAB-100")
        self.assertEqual(second["availability"], "out_of_stock")

        refreshed = await connector.fetch_price_and_stock(offers[0]["external_product_id"])
        self.assertEqual(refreshed["external_product_id"], offers[0]["external_product_id"])
        self.assertEqual(refreshed["price"], "49.9")
        self.assertEqual(refreshed["availability"], "in_stock")

    async def test_sabina_multiple_variants_without_distinct_urls_fail_closed(self):
        product_url = "https://www.sabina.com/en/perfume/123-example"
        parent = {
            "url": product_url,
            "offer": {"price": 79.90, "currency": "EUR", "availability": "in_stock"},
            "variants": [
                {"size_ml": 50, "price_num": 49.90, "url": product_url},
                {"size_ml": 100, "price_num": 79.90, "url": product_url},
            ],
        }
        connector = LegacyScraperConnector(
            "sabina",
            SimpleNamespace(
                extract_product_page=lambda session, url, query, authoritative_search: dict(parent)
            ),
        )
        with self.assertRaisesRegex(ValueError, "distinct retailer variant URLs"):
            await connector.fetch_offers(product_url)

    async def test_sabina_variants_reject_external_retailer_urls(self):
        product_url = "https://www.sabina.com/en/perfume/123-example"
        parent = {
            "url": product_url,
            "variants": [{
                "size_ml": 50, "price_num": 49.90,
                "url": "https://attacker.example/products/50ml",
            }],
        }
        connector = LegacyScraperConnector(
            "sabina",
            SimpleNamespace(
                extract_product_page=lambda session, url, query, authoritative_search: dict(parent)
            ),
        )
        with self.assertRaisesRegex(ValueError, "HTTPS Sabina retailer host"):
            await connector.fetch_offers(product_url)

    async def test_required_retailers_reject_foreign_hosts_before_product_parser(self):
        cases = {
            "deloox": "https://www.deloox.be/products/example",
            "sabina": "https://www.sabina.com/en/perfume/example",
            "easycosmetic": "https://www.easycosmetic.de/p/example",
            "parfumzentrum": "https://www.parfum-zentrum.de/p/example",
        }
        for store_key, valid_url in cases.items():
            parser = Mock(return_value={"url": valid_url, "name": "Example"})
            connector = LegacyScraperConnector(
                store_key, SimpleNamespace(extract_product_page=parser)
            )
            with self.subTest(store=store_key):
                with self.assertRaisesRegex(ValueError, "canonical HTTPS retailer host"):
                    await connector.fetch_product(
                        "https://attacker.example/products/example"
                    )
                parser.assert_not_called()


    async def test_required_retailers_reject_credentials_and_nonstandard_ports(self):
        parser = Mock(return_value={"url": "https://www.deloox.be/product/123", "name": "Example"})
        connector = LegacyScraperConnector(
            "deloox", SimpleNamespace(extract_product_page=parser)
        )
        for invalid_url in (
            "https://user@www.deloox.be/product/123",
            "https://www.deloox.be:444/product/123",
        ):
            with self.subTest(url=invalid_url):
                with self.assertRaisesRegex(ValueError, "canonical HTTPS retailer host"):
                    await connector.fetch_product(invalid_url)
        parser.assert_not_called()


    async def test_required_retailers_reject_off_domain_parser_destinations(self):
        cases = {
            "deloox": "https://www.deloox.be/products/example",
            "sabina": "https://www.sabina.com/en/perfume/example",
            "easycosmetic": "https://www.easycosmetic.de/p/example",
            "parfumzentrum": "https://www.parfum-zentrum.de/p/example",
        }
        for store_key, valid_url in cases.items():
            parser = Mock(return_value={
                "url": valid_url,
                "product_url": "https://attacker.example/products/redirected",
                "name": "Example",
            })
            connector = LegacyScraperConnector(
                store_key, SimpleNamespace(extract_product_page=parser)
            )
            with self.subTest(store=store_key):
                with self.assertRaisesRegex(ValueError, "product response must remain"):
                    await connector.fetch_product(valid_url)
                parser.assert_called_once()


    async def test_bplatz_fetch_rejects_non_retailer_hosts_and_http(self):
        parser = Mock()
        connector = LegacyScraperConnector(
            "bplatz",
            SimpleNamespace(extract_product_page=parser),
        )
        for url in (
            "https://example.com/products/liquid-brun",
            "http://bplatz.de/products/liquid-brun",
        ):
            with self.subTest(url=url):
                with self.assertRaisesRegex(ValueError, "canonical HTTPS retailer host"):
                    await connector.fetch_product(url)
        parser.assert_not_called()

    async def test_bplatz_fetch_rejects_off_domain_redirect_result(self):
        parser = Mock(return_value={
            "name": "Liquid Brun",
            "url": "https://attacker.example/products/liquid-brun",
        })
        connector = LegacyScraperConnector(
            "bplatz",
            SimpleNamespace(extract_product_page=parser),
        )
        with self.assertRaisesRegex(ValueError, "product response must remain"):
            await connector.fetch_product(
                "https://bplatz.de/products/liquid-brun"
            )

    async def test_bplatz_fetch_accepts_retailer_subdomain(self):
        url = "https://en.bplatz.de/products/liquid-brun"
        expected = {"name": "Liquid Brun", "url": url}
        parser = Mock(return_value=expected)
        connector = LegacyScraperConnector(
            "bplatz",
            SimpleNamespace(extract_product_page=parser),
        )
        record = await connector.fetch_product(url)
        self.assertEqual(record["url"], url)
        parser.assert_called_once()

    async def test_parfumcity_fetch_rejects_non_retailer_hosts(self):
        connector = LegacyScraperConnector(
            "parfumcity",
            SimpleNamespace(extract_product_page=lambda session, url, query: []),
        )
        with self.assertRaisesRegex(ValueError, "canonical HTTPS retailer host"):
            await connector.fetch_product(
                "https://example.com/products/liquid-brun?variant=301"
            )

if __name__ == "__main__":
    unittest.main()
