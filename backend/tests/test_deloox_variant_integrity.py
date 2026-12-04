import unittest

from scrapers.deloox import scraper
import catalog_engine as catalog


class DelooxVariantIntegrityTests(unittest.TestCase):
    def test_product_page_with_wrong_explicit_size_is_rejected(self):
        html = """
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "French Avenue Liquid Brun 150 ml",
            "brand": {"@type": "Brand", "name": "French Avenue"},
            "offers": {"@type": "Offer", "price": "44.79", "priceCurrency": "EUR"}
          }
          </script>
        </head><body><h1>French Avenue Liquid Brun 150 ml</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.be/produit/123/liquid-brun-150-ml",
            html,
            "Liquid Brun 100 ml",
        )
        self.assertIsNone(result)


    def test_product_page_with_structured_150ml_size_is_rejected_even_when_title_and_url_omit_size(self):
        html = """
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "French Avenue Liquid Brun",
            "brand": {"@type": "Brand", "name": "French Avenue"},
            "size": {"@type": "QuantitativeValue", "value": 150, "unitText": "ml"},
            "offers": {"@type": "Offer", "price": "44.79", "priceCurrency": "EUR"}
          }
          </script>
        </head><body><h1>French Avenue Liquid Brun</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.be/produit/123/liquid-brun",
            html,
            "Liquid Brun 100 ml",
        )
        self.assertIsNone(result)

    def test_explicit_size_request_fails_closed_when_page_has_no_size_evidence(self):
        html = """
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "French Avenue Liquid Brun",
            "brand": {"@type": "Brand", "name": "French Avenue"},
            "offers": {"@type": "Offer", "price": "44.79", "priceCurrency": "EUR"}
          }
          </script>
        </head><body><h1>French Avenue Liquid Brun</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.be/produit/123/liquid-brun",
            html,
            "Liquid Brun 100 ml",
        )
        self.assertIsNone(result)

    def test_structured_matching_size_is_accepted(self):
        html = """
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "French Avenue Liquid Brun Eau de Parfum 100 ml",
            "brand": {"@type": "Brand", "name": "French Avenue"},
            "size": {"@type": "QuantitativeValue", "value": 100, "unitText": "ml"},
            "offers": {"@type": "Offer", "price": "32.99", "priceCurrency": "EUR"}
          }
          </script>
        </head><body><h1>French Avenue Liquid Brun Eau de Parfum 100 ml</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.be/produit/123/liquid-brun-eau-de-parfum-100-ml",
            html,
            "Liquid Brun Eau de Parfum 100 ml",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["offer"]["price"], 32.99)


    def test_multiple_jsonld_offers_select_the_exact_requested_size(self):
        html = """
        <html><head><script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Valentino Born in Roma Donna Eau de Parfum",
          "brand": {"@type": "Brand", "name": "Valentino"},
          "offers": [
            {"@type": "Offer", "size": {"@type": "QuantitativeValue", "value": 30, "unitText": "ml"}, "price": "60.99", "priceCurrency": "EUR"},
            {"@type": "Offer", "size": {"@type": "QuantitativeValue", "value": 50, "unitText": "ml"}, "price": "82.59", "priceCurrency": "EUR"},
            {"@type": "Offer", "size": {"@type": "QuantitativeValue", "value": 100, "unitText": "ml"}, "price": "109.99", "priceCurrency": "EUR"}
          ]
        }
        </script></head><body><h1>Valentino Born in Roma Donna Eau de Parfum</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.lu/produit/1215287/valentino-born-in-roma-donna-eau-de-parfum-50-ml.html",
            html,
            "Valentino Born in Roma Donna Eau de Parfum 50 ml",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["offer"]["price"], 82.59)

    def test_multiple_jsonld_offers_without_offer_level_size_fail_closed(self):
        html = """
        <html><head><script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Valentino Born in Roma Donna Eau de Parfum",
          "brand": {"@type": "Brand", "name": "Valentino"},
          "size": {"@type": "QuantitativeValue", "value": 50, "unitText": "ml"},
          "offers": [
            {"@type": "Offer", "price": "80.79", "priceCurrency": "EUR"},
            {"@type": "Offer", "price": "82.59", "priceCurrency": "EUR"}
          ]
        }
        </script></head><body><h1>Valentino Born in Roma Donna Eau de Parfum</h1></body></html>
        """
        result = scraper._product(
            "https://www.deloox.lu/produit/1215287/valentino-born-in-roma-donna-eau-de-parfum-50-ml.html",
            html,
            "Valentino Born in Roma Donna Eau de Parfum 50 ml",
        )
        self.assertIsNone(result)

    def test_out_of_stock_deloox_offer_remains_visible_without_price(self):
        # Confirmed stock status should be visible, but it must not invent a price.
        self.assertFalse(catalog._should_hide_deloox_offer("deloox", "out_of_stock", None))
        self.assertFalse(catalog._should_hide_deloox_offer("deloox", "out_of_stock", 44.79))
        self.assertTrue(catalog._should_hide_deloox_offer("deloox", "in_stock", None))
        self.assertFalse(catalog._should_hide_deloox_offer("deloox", "in_stock", 32.99))
        self.assertTrue(catalog._should_hide_deloox_offer("deloox", "discontinued", None))
        self.assertFalse(catalog._should_hide_deloox_offer("sabina", "out_of_stock", 38.90))

    def test_limited_edition_150ml_out_of_stock_is_parsed_without_price(self):
        html = """
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "French Avenue Liquid Brun Limited Edition 150 ml",
            "brand": {"@type": "Brand", "name": "French Avenue"},
            "size": {"@type": "QuantitativeValue", "value": 150, "unitText": "ml"},
            "offers": {"@type": "Offer", "availability": "https://schema.org/OutOfStock", "priceCurrency": "EUR"}
          }
          </script>
        </head><body>
          <h1>French Avenue Liquid Brun Limited Edition 150 ml</h1>
          <div class="availability">Out of stock</div>
        </body></html>
        """
        url = "https://www.deloox.be/produit/1385920/french-avenue-liquid-brun-extrait-de-parfum-limited-edition-150-ml.html"
        result = scraper.extract_product_page(None, url, html=html)
        self.assertIsNotNone(result)
        self.assertEqual(result["attributes"]["size_ml"]["value"], 150)
        self.assertEqual(result["offer"]["availability"], "out_of_stock")
        self.assertIsNone(result["offer"]["price"])
        self.assertIsNone(result["price"])

        # An explicit 150 ml variant must never satisfy the 100 ml search.
        self.assertIsNone(scraper._product(url, html, "Liquid Brun Limited Edition 100 ml"))


    def test_supplied_interstitial_html_uses_browser_rendered_product_document(self):
        from unittest.mock import patch

        url = "https://www.deloox.be/produit/1323660/rasasi-hawas-ice-eau-de-parfum-100-ml.html"
        interstitial = "<html><body>Checking your browser...</body></html>"
        rendered = """
        <html><head><script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "Rasasi Hawas Ice Eau de Parfum 100 ml",
          "brand": {"@type": "Brand", "name": "Rasasi"},
          "gtin13": "614514331040",
          "size": {"@type": "QuantitativeValue", "value": 100, "unitText": "ml"},
          "offers": {"@type": "Offer", "price": "29.99", "priceCurrency": "EUR",
                     "availability": "https://schema.org/InStock"}
        }
        </script></head><body><h1>Rasasi Hawas Ice Eau de Parfum 100 ml</h1>
        <button>Add to cart</button></body></html>
        """
        with patch.object(scraper, "_browser_product_document", return_value=(rendered, url)) as fallback:
            result = scraper.extract_product_page(None, url, query="Rasasi Hawas Ice 100 ml", html=interstitial)
        fallback.assert_called_once_with(url)
        self.assertIsNotNone(result)
        self.assertEqual(result["name"], "Rasasi Hawas Ice Eau de Parfum 100 ml")
        self.assertEqual(result["price_num"], 29.99)
        self.assertEqual(result["gtin"], "614514331040")

    def test_supplied_complete_html_does_not_use_browser_fallback(self):
        from unittest.mock import patch

        url = "https://www.deloox.be/produit/123/liquid-brun-eau-de-parfum-100-ml.html"
        html = """
        <html><head><script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product",
         "name":"French Avenue Liquid Brun Eau de Parfum 100 ml",
         "brand":{"@type":"Brand","name":"French Avenue"},
         "size":{"@type":"QuantitativeValue","value":100,"unitText":"ml"},
         "offers":{"@type":"Offer","price":"32.99","priceCurrency":"EUR"}}
        </script></head><body><h1>French Avenue Liquid Brun Eau de Parfum 100 ml</h1></body></html>
        """
        html += " " * 8000
        with patch.object(scraper, "_browser_product_document") as fallback:
            result = scraper.extract_product_page(None, url, query="Liquid Brun 100 ml", html=html)
        fallback.assert_not_called()
        self.assertIsNotNone(result)
        self.assertEqual(result["price_num"], 32.99)



if __name__ == "__main__":
    unittest.main()


    def test_deloox_product_fetch_rejects_off_domain_redirect_before_parsing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        response = SimpleNamespace(
            status_code=200,
            url="https://evil.example/collect",
            text="<html><head><script type='application/ld+json'>{}</script></head><body><h1>Product</h1></body></html>",
        )
        session = Mock()
        session.get.return_value = response

        result = scraper.extract_product_page(
            session,
            "https://www.deloox.be/produit/123/example",
            query="Example",
        )

        self.assertIsNone(result)
        session.get.assert_called_once()

    def test_deloox_product_url_requires_https_and_canonical_authority(self):
        self.assertTrue(scraper._is_deloox_url("https://www.deloox.be/produit/123/example"))
        for url in (
            "http://www.deloox.be/produit/123/example",
            "https://evil.example/produit/123/example",
            "https://www.deloox.be.evil.example/produit/123/example",
            "https://user@www.deloox.be/produit/123/example",
            "https://www.deloox.be:8443/produit/123/example",
        ):
            with self.subTest(url=url):
                self.assertFalse(scraper._is_deloox_url(url))
