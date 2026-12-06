from __future__ import annotations

import unittest
from unittest.mock import patch

from scrapers.bplatz import datawebot_provider as provider


class DatawebotBplatzProviderTests(unittest.TestCase):
    def test_search_maps_only_canonical_bplatz_product_urls(self):
        payload = {
            "meta": {"as_of": "2026-12-06T00:00:00Z"},
            "products": [
                {"title": "Liquid Brun EDP 100 ml", "url": "https://bplatz.de/products/liquid-brun",
                 "price": {"amount": 24.9, "currency": "EUR"}, "availability": "in_stock"},
                {"title": "External", "url": "https://example.com/products/x"},
            ],
        }
        with patch.object(provider, "_submit", return_value=payload) as submit:
            report = provider.search("Liquid Brun")
        submit.assert_called_once()
        self.assertEqual(report["status"], "success")
        self.assertEqual(len(report["results"]), 1)
        self.assertEqual(report["results"][0]["url"], "https://bplatz.de/products/liquid-brun")
        self.assertEqual(report["results"][0]["offer"]["price"], 24.9)

    def test_product_details_map_explicit_currency_stock_and_identity(self):
        payload = {"product": {
            "title": "Liquid Brun Eau de Parfum 100 ml",
            "url": "https://bplatz.de/products/liquid-brun",
            "price": {"amount": 24.9, "currency": "EUR"},
            "availability": "in_stock",
            "image_url": "https://cdn.example/image.jpg",
            "details": {"brand": "French Avenue", "identifiers": [
                {"type": "gtin", "value": "54015243419916"},
                {"type": "source_sku", "value": "LB100"},
            ]},
        }}
        with patch.object(provider, "_submit", return_value=payload):
            raw = provider.fetch_product("https://bplatz.de/products/liquid-brun")
        self.assertEqual(raw["brand"], "French Avenue")
        self.assertEqual(raw["gtin"], "54015243419916")
        self.assertEqual(raw["sku"], "LB100")
        self.assertTrue(raw["currency_explicit"])
        self.assertEqual(raw["offer"]["currency"], "EUR")
        self.assertEqual(raw["availability"], "in_stock")
        self.assertEqual(raw["size_ml"], 100)

    def test_multiple_different_variant_prices_are_not_collapsed(self):
        payload = {"product": {
            "title": "Liquid Brun Eau de Parfum",
            "url": "https://bplatz.de/products/liquid-brun",
            "price": {"amount": 24.9, "currency": "EUR"},
            "availability": "in_stock",
            "details": {"variants": [
                {"final_price": 24.9}, {"final_price": 39.9},
            ]},
        }}
        with patch.object(provider, "_submit", return_value=payload):
            raw = provider.fetch_product("https://bplatz.de/products/liquid-brun")
        self.assertIsNone(raw["price_num"])
        self.assertIsNone(raw["offer"]["price"])


    def test_missing_currency_stays_unknown_instead_of_defaulting_to_eur(self):
        payload = {"product": {
            "title": "Liquid Brun Eau de Parfum 100 ml",
            "url": "https://bplatz.de/products/liquid-brun",
            "price": {"amount": 24.9, "currency": None},
            "availability": "in_stock",
            "details": {"brand": "French Avenue"},
        }}
        with patch.object(provider, "_submit", return_value=payload):
            raw = provider.fetch_product("https://bplatz.de/products/liquid-brun")
        self.assertIsNone(raw["currency"])
        self.assertIsNone(raw["offer"]["currency"])
        self.assertFalse(raw["currency_explicit"])

    def test_search_rejects_bplatz_lookalike_host(self):
        payload = {"products": [
            {"title": "Liquid Brun", "url": "https://bplatz.de.attacker.example/products/liquid-brun"},
            {"title": "Liquid Brun", "url": "https://bplatz.de/products/liquid-brun"},
        ]}
        with patch.object(provider, "_submit", return_value=payload):
            report = provider.search("Liquid Brun")
        self.assertEqual([row["url"] for row in report["results"]],
                         ["https://bplatz.de/products/liquid-brun"])

    def test_product_fetch_rejects_non_bplatz_hosts(self):
        with self.assertRaisesRegex(ValueError, "canonical product URL"):
            provider.fetch_product("https://example.com/products/item")

    def test_search_no_results_is_a_verified_empty_result_not_an_outage(self):
        payload = {
            "status": "failed",
            "error": {
                "code": "no_results",
                "message": 'Nothing found for "Givenchy Gentleman Society". Try other words.',
            },
        }
        with patch.object(provider, "_request", return_value=payload):
            report = provider.search("Givenchy Gentleman Society")
        self.assertEqual(report["status"], "success")
        self.assertTrue(report["verified"])
        self.assertEqual(report["results"], [])
        self.assertTrue(report["details"]["verified_empty"])

    def test_product_details_no_results_remains_an_extraction_error(self):
        payload = {
            "status": "failed",
            "error": {"code": "no_results", "message": "Product not found"},
        }
        with patch.object(provider, "_request", return_value=payload):
            with self.assertRaisesRegex(provider.DatawebotError, "no_results"):
                provider._submit(
                    provider.PRODUCT_ENDPOINT,
                    "https://bplatz.de/products/missing-product",
                )


if __name__ == "__main__":
    unittest.main()
