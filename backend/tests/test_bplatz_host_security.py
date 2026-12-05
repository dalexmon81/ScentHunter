from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from scrapers.bplatz.scraper import (
    _discover_from_sitemap, _search_report, add_candidate,
    is_allowed_bplatz_url, request_bplatz,
)


class BplatzHostSecurityTests(unittest.TestCase):
    def test_only_explicit_https_bplatz_hosts_are_allowed(self):
        for url in ("https://bplatz.de/products/item", "https://www.bplatz.de/products/item",
                    "https://en.bplatz.de/products/item"):
            self.assertTrue(is_allowed_bplatz_url(url))
        for url in ("http://bplatz.de/products/item", "https://evil.example/products/item",
                    "https://bplatz.de.evil.example/products/item", "https://evil.bplatz.de/products/item",
                    "https://user@bplatz.de/products/item", "https://bplatz.de:8443/products/item",
                    "//evil.example/products/item"):
            self.assertFalse(is_allowed_bplatz_url(url))

    def test_external_redirect_is_blocked_before_second_request(self):
        first = Mock(status_code=302, headers={"Location": "https://evil.example/steal"})
        first.close = Mock()
        session = Mock()
        session.get.return_value = first
        with self.assertRaisesRegex(RuntimeError, "redirect outside approved"):
            request_bplatz(session, "https://bplatz.de/products/item")
        session.get.assert_called_once()
        first.close.assert_called_once()

    def test_redirect_between_approved_hosts_is_followed_without_auto_redirect(self):
        redirect = Mock(status_code=301, headers={"Location": "https://en.bplatz.de/products/item"})
        redirect.close = Mock()
        final = Mock(status_code=200)
        session = Mock()
        session.get.side_effect = [redirect, final]
        self.assertIs(request_bplatz(session, "https://bplatz.de/products/item"), final)
        self.assertEqual(session.get.call_count, 2)
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_empty_result_is_not_verified_when_any_discovery_source_is_incomplete(self):
        with patch("scrapers.bplatz.scraper.discover", return_value=(
            [], [{"source": "shopify_products_json", "status": "incomplete",
                  "error": "incomplete: products_json_page_cap_reached"}], True
        )):
            report = _search_report("Liquid Brun")
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["verified"])
        self.assertFalse(report["details"]["verified_empty"])
        self.assertFalse(report["details"]["discovery_complete"])

    def test_product_fetch_http_failure_is_not_reported_as_verified_empty(self):
        response = Mock(status_code=503, headers={})
        response.close = Mock()
        session = Mock()
        session.get.return_value = response
        with patch("scrapers.bplatz.scraper.requests.Session", return_value=session), \
             patch("scrapers.bplatz.scraper.discover", return_value=(
                 ["https://bplatz.de/products/liquid-brun"], [], True
             )):
            report = _search_report("Liquid Brun")
        self.assertEqual(report["status"], "unavailable")
        self.assertFalse(report["verified"])
        self.assertFalse(report["details"]["verified_empty"])
        self.assertFalse(report["details"]["product_fetch_complete"])
        self.assertEqual(report["details"]["product_fetch_errors"][0]["status"], "unavailable")
        session.close.assert_called_once()

    def test_sitemap_http_failure_is_reported_as_incomplete(self):
        response = Mock(status_code=403)
        response.close = Mock()
        session = Mock()
        session.get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "incomplete: sitemap_fetch_failed"):
            _discover_from_sitemap(session, "Liquid Brun", [], set())
        response.close.assert_called_once()

    def test_discovery_drops_external_product_links(self):
        candidates, seen = [], set()
        add_candidate("https://evil.example/products/liquid-brun", "Liquid Brun", candidates, seen)
        add_candidate("https://bplatz.de/products/liquid-brun", "Liquid Brun", candidates, seen)
        self.assertEqual(candidates, ["https://bplatz.de/products/liquid-brun"])


if __name__ == "__main__":
    unittest.main()
