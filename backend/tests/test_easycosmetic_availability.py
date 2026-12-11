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

    def test_sold_out_other_size_does_not_hide_selected_in_stock(self):
        # Azzaro The Most Wanted EDP/Parfum 100 ml, 2026-12-11: page
        # said "auf Lager" for the selected size, but the size selector
        # also renders "Ausverkauft" for another size; the whole-page
        # scan promoted the offer as out_of_stock. With both signals
        # present, the selected variant's JSON-LD decides.
        result = _parse_product_html(
            URL,
            _page(
                "https://schema.org/InStock",
                "<div>10 ml Ausverkauft</div>"
                "<div>50 ml</div><div>100 ml</div><div>150 ml</div>"
                "<div>auf Lager</div>",
            ),
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["availability"], "In stock")

    def test_both_signals_with_jsonld_out_of_stock_stays_out(self):
        result = _parse_product_html(
            URL,
            _page(
                "https://schema.org/OutOfStock",
                "<div>50 ml auf Lager</div><div>150 ml Ausverkauft</div>",
            ),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["availability"], "Out of stock")

    def test_visible_auf_lager_overrides_stale_jsonld_out_of_stock(self):
        result = _parse_product_html(
            URL,
            _page(
                "https://schema.org/OutOfStock",
                "<div>auf Lager</div>",
            ),
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["availability"], "In stock")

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
