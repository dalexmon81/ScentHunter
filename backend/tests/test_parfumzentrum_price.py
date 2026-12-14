from __future__ import annotations

import unittest

from bs4 import BeautifulSoup

from scrapers.parfumzentrum import scraper as parfumzentrum


class ParfumzentrumPriceTests(unittest.TestCase):
    def test_visible_discounted_price_beats_struck_structured_price(self):
        # Replica of the live Liquid Brun page (2026-12-11): visible
        # price 33,10 EUR (-3%), struck-through 34,12 EUR, and the
        # structured itemprop price still carrying the pre-discount
        # 34.12. The old scoring promoted 34.12.
        html = """<html><body><main><h1>Liquid Brun</h1>
        <div class="product-info">
          <meta itemprop="price" content="34.12">
          <div class="price"><span>33,10 €</span> <del>34,12 €</del></div>
          <p>inkl. MwSt. | Grundpreis: 330,96 €/l</p>
          <button>In den Warenkorb</button>
          <p>Auf Lager &gt; 5 Stück</p>
        </div></main></body></html>"""
        soup = BeautifulSoup(html, "html.parser")
        data = {"offers": {"price": "34.12", "priceCurrency": "EUR"}}
        self.assertEqual(parfumzentrum._extract_price(soup, data), 33.10)

    def _page(self, price_html):
        return f"""<html><body><main><h1>Liquid Brun</h1>
        <div class="product-info">
          <meta itemprop="price" content="34.12">
          {price_html}
          <p>inkl. MwSt. | Grundpreis: 330,96 €/l</p>
          <button>In den Warenkorb</button>
          <p>Auf Lager &gt; 5 Stück</p>
        </div></main></body></html>"""

    def test_class_marked_struck_price_does_not_win(self):
        # Re-fetch after PR #1147 still promoted 34,12 EUR: that fix
        # only collected struck prices from del/s/strike tags. When
        # the old price is marked up with a class, the rule must
        # still fire.
        for price_html in (
            '<div class="price"><span>33,10 €</span> '
            '<span class="old-price">34,12 €</span></div>',
            '<div class="price"><span>33,10 €</span> '
            '<span class="crossed-out">34,12 €</span></div>',
            '<div class="price"><span>33,10 €</span> '
            '<span style="text-decoration: line-through">34,12 €</span></div>',
        ):
            soup = BeautifulSoup(self._page(price_html), "html.parser")
            data = {"offers": {"price": "34.12", "priceCurrency": "EUR"}}
            self.assertEqual(parfumzentrum._extract_price(soup, data), 33.10)

    def test_discount_wrapper_does_not_exclude_sale_price(self):
        # A public sale price in a discount/discounted wrapper is
        # not code pricing and must stay a candidate.
        for price_html in (
            '<div class="price discount"><span>33,10 €</span> '
            '<del>34,12 €</del></div>',
            '<div class="price price--discounted"><span>33,10 €</span> '
            '<del>34,12 €</del></div>',
        ):
            soup = BeautifulSoup(self._page(price_html), "html.parser")
            data = {"offers": {"price": "34.12", "priceCurrency": "EUR"}}
            self.assertEqual(parfumzentrum._extract_price(soup, data), 33.10)

    def test_plain_price_without_discount_is_unchanged(self):
        html = """<html><body><main><h1>Liquid Brun</h1>
        <div class="product-info">
          <meta itemprop="price" content="34.12">
          <div class="price"><span>34,12 €</span></div>
          <p>inkl. MwSt.</p>
          <button>In den Warenkorb</button>
          <p>Auf Lager</p>
        </div></main></body></html>"""
        soup = BeautifulSoup(html, "html.parser")
        data = {"offers": {"price": "34.12", "priceCurrency": "EUR"}}
        self.assertEqual(parfumzentrum._extract_price(soup, data), 34.12)

    def test_code_price_does_not_win_via_struck_rule(self):
        # A lower code/coupon price must not be promoted just because
        # the public price also appears struck through elsewhere.
        html = """<html><body><main><h1>Liquid Brun</h1>
        <div class="product-info">
          <meta itemprop="price" content="34.12">
          <div class="price"><span>34,12 €</span> <del>34,12 €</del></div>
          <p>Preis inkl. Code: 29,99 €</p>
          <p>inkl. MwSt.</p>
          <button>In den Warenkorb</button>
          <p>Auf Lager</p>
        </div></main></body></html>"""
        soup = BeautifulSoup(html, "html.parser")
        data = {"offers": {"price": "34.12", "priceCurrency": "EUR"}}
        self.assertEqual(parfumzentrum._extract_price(soup, data), 34.12)


if __name__ == "__main__":
    unittest.main()
