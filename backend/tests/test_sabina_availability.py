from __future__ import annotations

import unittest

from bs4 import BeautifulSoup

from scrapers.sabina.scraper import availability_from_product_page


class SabinaAvailabilityTests(unittest.TestCase):
    def test_product_unavailable_message_overrides_stale_jsonld_in_stock(self):
        html = """
        <html><head>
          <script type="application/ld+json">
            {"@type":"Product","offers":{"@type":"Offer",
             "availability":"https://schema.org/InStock"}}
          </script>
        </head><body>
          <main class="product-container">
            <h1>French Avenue Liquid Brun Limited Edition</h1>
            <p>Este producto no está disponible</p>
            <button class="add-to-cart" disabled>Añadir a la cesta</button>
          </main>
        </body></html>
        """
        availability, source = availability_from_product_page(BeautifulSoup(html, "html.parser"))
        self.assertEqual(availability, "out_of_stock")
        self.assertEqual(source, "sabina_product_unavailable_message")

    def test_explicit_jsonld_out_of_stock_is_preserved(self):
        html = """
        <html><body><main class="product-container">
          <h1>Liquid Brun</h1>
        </main></body></html>
        """
        availability, source = availability_from_product_page(
            BeautifulSoup(html, "html.parser"),
            {"availability": "https://schema.org/OutOfStock"},
        )
        self.assertEqual(availability, "out_of_stock")
        self.assertEqual(source, "sabina_html_availability")

    def test_unavailable_text_on_related_product_does_not_mark_current_product_out_of_stock(self):
        html = """
        <html><body><main>
          <section class="product-container">
            <h1>Liquid Brun</h1>
            <button class="add-to-cart">Añadir a la cesta</button>
          </section>
          <section class="related-products">
            <p>Producto agotado</p>
          </section>
        </main></body></html>
        """
        availability, source = availability_from_product_page(BeautifulSoup(html, "html.parser"))
        self.assertEqual(availability, "in_stock")
        self.assertEqual(source, "sabina_purchase_control")
    def test_english_out_of_stock_page_with_cross_sell_buttons(self):
        # Replica of the live /en/ Liquid Brun page (2026-12-11): English
        # out-of-stock message, JSON-LD OutOfStock, and active "Add to
        # cart" buttons only in the cross-sell block. This used to be
        # promoted as in_stock.
        html = """
        <html><body><main>
          <h1>Liquid Brun</h1>
          <p>Price: 40,80 €</p>
          <p>Product out of stock. Do you want us to let you know when
             it's available?</p>
          <section class="also-bought">
            <h2>Customers who buy this item also bought:</h2>
            <button class="add-to-cart">Add to cart</button>
            <button class="add-to-cart">Add to cart</button>
          </section>
        </main></body></html>
        """
        availability, source = availability_from_product_page(
            BeautifulSoup(html, "html.parser"),
            {"availability": "https://schema.org/OutOfStock"},
        )
        self.assertEqual(availability, "out_of_stock")
        self.assertEqual(source, "sabina_product_unavailable_message")

    def test_jsonld_out_of_stock_not_overridden_by_purchase_control(self):
        html = """
        <html><body><main>
          <h1>Liquid Brun</h1>
          <section class="also-bought">
            <button class="add-to-cart">Add to cart</button>
          </section>
        </main></body></html>
        """
        availability, source = availability_from_product_page(
            BeautifulSoup(html, "html.parser"),
            {"availability": "https://schema.org/OutOfStock"},
        )
        self.assertEqual(availability, "out_of_stock")
        self.assertEqual(source, "sabina_html_availability")

    def test_active_product_purchase_control_remains_in_stock_without_unavailable_message(self):
        html = """
        <html><body><main class="product-container">
          <h1>Liquid Brun</h1>
          <button class="add-to-cart">Añadir a la cesta</button>
        </main></body></html>
        """
        availability, source = availability_from_product_page(BeautifulSoup(html, "html.parser"))
        self.assertEqual(availability, "in_stock")
        self.assertEqual(source, "sabina_purchase_control")


class SabinaDiscoveryDeadlineTests(unittest.TestCase):
    def test_expired_deadline_returns_timeout_without_network_request(self):
        from unittest.mock import patch
        from time import time
        from scrapers.sabina import scraper

        with patch.object(scraper, "_discover_product_candidates", side_effect=AssertionError("network discovery must not start")):
            report = scraper.search_stream("Dior Sauvage", deadline=time() - 1)

        self.assertEqual(report["status"], "timeout")
        self.assertEqual(report["details"]["exception"], "Timeout")

    def test_search_stream_passes_deadline_to_search(self):
        from unittest.mock import patch
        from scrapers.sabina import scraper

        with patch.object(scraper, "search", return_value=[]) as search:
            report = scraper.search_stream("Dior Sauvage", deadline=123.0)

        search.assert_called_once_with("Dior Sauvage", deadline=123.0)
        self.assertEqual(report["status"], "success")


if __name__ == "__main__":
    unittest.main()
