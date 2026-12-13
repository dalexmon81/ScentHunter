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




class EasycosmeticVariantSlugSizeTests(unittest.TestCase):
    def test_size_from_variant_slug_when_title_has_no_size(self):
        # Real Easycosmetic variant URL: title "Ariana Grande R.E.M.
        # Eau de Parfum Spray" (no size), slug "...-edp-vapo-30ml.aspx
        # ?variant=84322". Size stayed None -> incomplete_variant_identity.
        url = ("https://www.easycosmetic.de/ariana-grande/rem/"
               "ariana-grande-rem-edp-vapo-30ml.aspx?variant=84322")
        html = """
        <html><head><script type="application/ld+json">
          {"@type":"Product",
           "name":"Ariana Grande R.E.M. Eau de Parfum Spray",
           "brand":{"@type":"Brand","name":"Ariana Grande"},
           "offers":{"@type":"Offer","price":"33.99",
                     "priceCurrency":"EUR",
                     "availability":"https://schema.org/InStock"}}
        </script></head><body>
          <h1>Ariana Grande R.E.M. Eau de Parfum Spray</h1>
          <div>30 ml 50 ml 100 ml auf Lager</div>
        </body></html>"""
        result = _parse_product_html(url, html)
        self.assertIsNotNone(result)
        self.assertEqual(result["size_ml"], 30)


class EasycosmeticConcentrationTests(unittest.TestCase):
    def _parse_title(self, title):
        html = f"<html><body><h1>{title}</h1></body></html>"
        return _parse_product_html(URL, html)

    def test_extracts_eau_de_parfum_from_selected_h1(self):
        result = self._parse_title("Guerlain Shalimar Eau de Parfum Refill 93 ml")
        self.assertEqual(result["concentration"], "edp")

    def test_extracts_eau_de_toilette_from_selected_h1(self):
        result = self._parse_title("Hermes Eau des Merveilles Eau de Toilette 100 ml")
        self.assertEqual(result["concentration"], "edt")

    def test_extracts_extrait_from_selected_h1(self):
        result = self._parse_title("Mancera Red Tobacco Extrait de Parfum 120 ml")
        self.assertEqual(result["concentration"], "extrait")

    def test_does_not_infer_concentration_from_non_perfume_title(self):
        result = self._parse_title("Creed Aventus Scented Candle")
        self.assertIsNone(result["concentration"])


if __name__ == "__main__":
    unittest.main()
