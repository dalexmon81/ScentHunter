from __future__ import annotations

import unittest

from scrapers.easycosmetic.scraper import _parse_product_html

URL = (
    "https://www.easycosmetic.de/french-avenue/liquid-brun/"
    "french-avenue-liquid-brun-edp-vapo.aspx"
)


def _page(jsonld_availability: str, body: str) -> str:
    return f"""
    <html><head>
      <script type="application/ld+json">
        {{"@type":"Product",
          "name":"French Avenue Liquid Brun Eau de Parfum Spray (100 ml)",
          "brand":{{"@type":"Brand","name":"French Avenue"}},
          "offers":{{"@type":"Offer","price":"25.99","priceCurrency":"EUR",
                     "availability":"{jsonld_availability}"}}}}
      </script>
    </head><body>
      <h1>French Avenue Liquid Brun Eau de Parfum Spray (100 ml)</h1>
      {body}
    </body></html>
    """


class EasycosmeticAvailabilityTests(unittest.TestCase):
    def test_visible_ausverkauft_overrides_stale_jsonld_in_stock(self):
        # Liquid Brun, 2026-12-11: page said "Ausverkauft" but the staged
        # evidence claimed in_stock. The visible sold-out signal must win.
        result = _parse_product_html(
            URL,
            _page(
                "https://schema.org/InStock",
                "<div>Ausverkauft</div>"
                "<div>Wir benachrichtigen Sie, sobald der Artikel "
                "wieder lieferbar ist.</div>",
            ),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["availability"], "Out of stock")

    def test_jsonld_out_of_stock_is_preserved(self):
        result = _parse_product_html(
            URL,
            _page("https://schema.org/OutOfStock", "<div>Ausverkauft</div>"),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["availability"], "Out of stock")

    def test_in_stock_page_remains_in_stock(self):
        result = _parse_product_html(
            URL,
            _page(
                "https://schema.org/InStock",
                "<div>Auf Lager</div><div>Sofort lieferbar</div>",
            ),
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["availability"], "In stock")


if __name__ == "__main__":
    unittest.main()
