from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from scrapers.bplatz import scraper
from scrapers.bplatz.datawebot_provider import DatawebotError


class BplatzDatawebotCreditFallbackTests(unittest.TestCase):
    def _product_html(self):
        product = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": {"@type": "Brand", "name": "Dior"},
            "sku": "BPL-12345",
            "gtin13": "3348901419612",
            "offers": {
                "@type": "Offer",
                "price": "89.90",
                "priceCurrency": "EUR",
                "availability": "https://schema.org/InStock",
            },
        }
        return (
            '<html><head><script type="application/ld+json">'
            + json.dumps(product)
            + '</script></head><body><h1>Dior Sauvage Eau de Parfum 100 ml</h1></body></html>'
        )

    def test_search_uses_first_party_parser_only_for_http_402(self):
        expected = {
            "status": "success",
            "verified": True,
            "results": [{"url": "https://bplatz.de/products/dior-sauvage"}],
            "details": {"verified_empty": False},
        }
        with patch.dict(os.environ, {"DATAWEBOT_API_KEY": "test-key"}):
            with patch(
                "scrapers.bplatz.datawebot_provider.search",
                side_effect=DatawebotError("error: Datawebot HTTP 402: credits exhausted", http_status=402),
            ), patch.object(scraper, "_search_report", return_value=expected) as fallback:
                report = scraper.search_stream("Dior Sauvage")

        fallback.assert_called_once_with("Dior Sauvage")
        self.assertEqual(report["status"], "success")
        self.assertEqual(report["details"]["provider"], "first_party_fallback")
        self.assertEqual(report["details"]["fallback_reason"], "datawebot_credit_exhausted")

    def test_search_does_not_mask_non_402_provider_errors(self):
        with patch.dict(os.environ, {"DATAWEBOT_API_KEY": "test-key"}):
            with patch(
                "scrapers.bplatz.datawebot_provider.search",
                side_effect=DatawebotError("blocked: Datawebot HTTP 403", http_status=403),
            ), patch.object(scraper, "_search_report") as fallback:
                report = scraper.search_stream("Dior Sauvage")

        fallback.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["details"]["provider"], "datawebot")

    def test_product_details_fall_back_to_first_party_html_only_on_http_402(self):
        url = "https://bplatz.de/products/dior-sauvage"
        with patch.dict(os.environ, {"DATAWEBOT_API_KEY": "test-key"}):
            with patch(
                "scrapers.bplatz.datawebot_provider.fetch_product",
                side_effect=DatawebotError("error: Datawebot HTTP 402: credits exhausted", http_status=402),
            ):
                parsed = scraper.extract_product_page(
                    None, url, "Dior Sauvage", html=self._product_html(),
                )

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["name"], "Dior Sauvage Eau de Parfum 100 ml")
        self.assertEqual(parsed["brand"], "Dior")
        self.assertEqual(parsed["price_num"], 89.90)
        self.assertEqual(parsed["currency"], "EUR")
        self.assertEqual(parsed["gtin"], "3348901419612")

    def test_product_details_keep_non_402_provider_errors_visible(self):
        with patch.dict(os.environ, {"DATAWEBOT_API_KEY": "test-key"}):
            with patch(
                "scrapers.bplatz.datawebot_provider.fetch_product",
                side_effect=DatawebotError("blocked: Datawebot HTTP 403", http_status=403),
            ):
                with self.assertRaisesRegex(DatawebotError, "HTTP 403"):
                    scraper.extract_product_page(
                        None, "https://bplatz.de/products/dior-sauvage",
                        "Dior Sauvage", html=self._product_html(),
                    )


if __name__ == "__main__":
    unittest.main()
