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
