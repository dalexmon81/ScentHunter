from __future__ import annotations

import json
import unittest

from scrapers.bplatz.scraper import parse_product_html


class BplatzProductIdentityParsingTests(unittest.TestCase):
    def _html(self, *, sku=None, gtin13=None):
        product = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": {"@type": "Brand", "name": "Dior"},
            "offers": {
                "@type": "Offer",
                "price": "89.90",
                "priceCurrency": "EUR",
                "availability": "https://schema.org/InStock",
            },
        }
        if sku is not None:
            product["sku"] = sku
        if gtin13 is not None:
            product["gtin13"] = gtin13
        return (
            '<html><head><script type="application/ld+json">'
            + json.dumps(product)
            + '</script></head><body><h1>Dior Sauvage Eau de Parfum 100 ml</h1></body></html>'
        )

    def test_extracts_sku_and_gtin13_from_product_jsonld(self):
        parsed = parse_product_html(
            self._html(sku="BPL-12345", gtin13="3348901419612"),
            "https://bplatz.de/products/dior-sauvage",
            "Dior Sauvage",
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["sku"], "BPL-12345")
        self.assertEqual(parsed["gtin"], "3348901419612")
        self.assertEqual(parsed["identity"]["gtin"], "3348901419612")
        self.assertEqual(parsed["identity"]["sku"], "BPL-12345")

    def test_missing_sku_and_gtin_remain_missing_not_inferred(self):
        parsed = parse_product_html(
            self._html(),
            "https://bplatz.de/products/dior-sauvage",
            "Dior Sauvage",
        )
        self.assertIsNotNone(parsed)
        self.assertIsNone(parsed["sku"])
        self.assertIsNone(parsed["gtin"])
        self.assertIsNone(parsed["identity"]["gtin"])

    def test_rejects_product_page_on_unapproved_final_host(self):
        parsed = parse_product_html(
            self._html(sku="BPL-12345", gtin13="3348901419612"),
            "https://evil.example/products/dior-sauvage",
            "Dior Sauvage",
        )
        self.assertIsNone(parsed)


if __name__ == "__main__":
    unittest.main()
