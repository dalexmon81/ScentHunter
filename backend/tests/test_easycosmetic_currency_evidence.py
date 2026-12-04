from __future__ import annotations

import unittest
from unittest.mock import patch
from types import SimpleNamespace

from app.connectors.legacy_scrapers import LegacyScraperConnector
from scrapers.easycosmetic import scraper


PRODUCT_URL = (
    "https://www.easycosmetic.de/giorgio-armani/acqua-di-gio/"
    "giorgio-armani-acqua-di-gio-eau-de-parfum-100ml.aspx"
)


class EasycosmeticCurrencyEvidenceTests(unittest.TestCase):

    def test_search_uses_explicit_variant_urls_without_parent_duplicate(self):
        variant_30 = PRODUCT_URL + "?variant=78097"
        variant_50 = PRODUCT_URL + "?variant=78098"
        candidate_html = f"""
        <html><body>
          <a href="{variant_30}">30 ml</a>
          <a href="{variant_50}">50 ml</a>
          <a href="{variant_50}">50 ml duplicate</a>
          <a href="https://www.easycosmetic.de/other/product.aspx?variant=99999">other</a>
          <a href="https://example.com/product.aspx?variant=88888">foreign</a>
        </body></html>
        """

        def request_html(url):
            if url == PRODUCT_URL:
                return candidate_html
            return "<html><body>page</body></html>"

        def parse_product(url, html):
            return {"url": url, "price_num": 30.0 if "78097" in url else 50.0}

        with (
            patch.object(scraper, "_request_html", side_effect=request_html),
            patch.object(scraper, "_extract_candidate_links", return_value=[{"url": PRODUCT_URL}]),
            patch.object(scraper, "_parse_product_html", side_effect=parse_product) as parse,
        ):
            results = scraper.search("Acqua di Gio")

        parsed_urls = [call.args[0] for call in parse.call_args_list]
        self.assertEqual(
            parsed_urls,
            [variant_30, variant_50],
        )
        self.assertEqual(
            {row["url"] for row in results},
            {variant_30, variant_50},
        )
        self.assertEqual(scraper.search._last_variant_url_count, 2)

    def test_search_keeps_parent_url_when_no_explicit_variants_exist(self):
        def request_html(url):
            return "<html><body>product without variant links</body></html>"

        with (
            patch.object(scraper, "_request_html", side_effect=request_html),
            patch.object(scraper, "_extract_candidate_links", return_value=[{"url": PRODUCT_URL}]),
            patch.object(
                scraper, "_parse_product_html",
                return_value={"url": PRODUCT_URL, "price_num": 89.99},
            ) as parse,
        ):
            results = scraper.search("Acqua di Gio")

        parse.assert_called_once()
        self.assertEqual(parse.call_args.args[0], PRODUCT_URL)
        self.assertEqual(results[0]["url"], PRODUCT_URL)
        self.assertEqual(scraper.search._last_variant_url_count, 1)

    def test_brand_falls_back_to_verified_easycosmetic_product_path(self):
        html = """
        <html><body><main><article class="product-detail">
          <h1>Giorgio Armani Acqua di Gio Eau de Parfum 100 ml</h1>
          <div class="product-price"><span>89,99</span><span> €</span></div>
          <p>Auf Lager</p>
        </article></main></body></html>
        """
        parsed = scraper._parse_product_html(PRODUCT_URL, html)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["brand"], "Giorgio Armani")

        connector = LegacyScraperConnector("easycosmetic", SimpleNamespace())
        normalized = connector.parse_raw(parsed)
        self.assertEqual(normalized["brand_raw"], "Giorgio Armani")

    def test_visible_euro_price_is_bound_to_the_selected_product_price(self):
        html = """
        <html><body><main><article class="product-detail">
          <h1>Giorgio Armani Acqua di Gio Eau de Parfum 100 ml</h1>
          <div class="product-price"><span>89,99</span><span> €</span></div>
          <p>Auf Lager</p>
        </article></main></body></html>
        """
        parsed = scraper._parse_product_html(PRODUCT_URL, html)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price_num"], 89.99)
        self.assertTrue(parsed["available"])
        evidence = parsed["raw_data"]["currency_evidence"]
        self.assertEqual(evidence["currency"], "EUR")
        self.assertEqual(evidence["source"], "product_price_display")
        self.assertEqual(evidence["matched_price"], "89.99")

        connector = LegacyScraperConnector("easycosmetic", SimpleNamespace())
        normalized = connector.parse_raw(parsed)
        self.assertEqual(normalized["price"], "89.99")
        self.assertEqual(normalized["currency"], "EUR")
        self.assertTrue(normalized["currency_explicit"])

    def test_product_level_jsonld_gtin_is_preserved_by_connector(self):
        html = """
        <html><body><main><article class="product-detail">
          <h1>Guerlain Shalimar Eau de Toilette Spray 50 ml</h1>
          <div class="product-price"><span>53,99</span><span> €</span></div>
          <p>Auf Lager</p>
          <script type="application/ld+json">
          {
            "@type": "Product",
            "name": "Guerlain Shalimar Eau de Toilette Spray",
            "gtin13": "3346470122000",
            "offers": {
              "@type": "Offer",
              "price": "53.99",
              "priceCurrency": "EUR",
              "availability": "https://schema.org/InStock"
            }
          }
          </script>
        </article></main></body></html>
        """
        parsed = scraper._parse_product_html(PRODUCT_URL, html)
        self.assertIsNotNone(parsed)

        connector = LegacyScraperConnector("easycosmetic", SimpleNamespace())
        normalized = connector.parse_raw(parsed)
        self.assertEqual(normalized["gtin"], "3346470122000")

    def test_numeric_price_without_visible_currency_is_not_explicit_eur(self):
        html = """
        <html><body><main><article class="product-detail">
          <h1>Giorgio Armani Acqua di Gio Eau de Parfum 100 ml</h1>
          <div class="product-price" data-price="89.99">89,99</div>
          <p>Auf Lager</p>
        </article></main></body></html>
        """
        parsed = scraper._parse_product_html(PRODUCT_URL, html)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price_num"], 89.99)
        self.assertNotIn("currency_evidence", parsed["raw_data"])

        connector = LegacyScraperConnector("easycosmetic", SimpleNamespace())
        normalized = connector.parse_raw(parsed)
        self.assertFalse(normalized["currency_explicit"])

    def test_euro_evidence_for_a_different_visible_amount_is_rejected(self):
        html = """
        <html><body><main><article class="product-detail">
          <h1>Giorgio Armani Acqua di Gio Eau de Parfum 100 ml</h1>
          <div class="product-price" data-price="89.99">79,99 €</div>
          <p>Auf Lager</p>
        </article></main></body></html>
        """
        parsed = scraper._parse_product_html(PRODUCT_URL, html)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price_num"], 89.99)
        self.assertNotIn("currency_evidence", parsed["raw_data"])


if __name__ == "__main__":
    unittest.main()
