from __future__ import annotations

import unittest
from unittest.mock import Mock

from scrapers.bplatz.scraper import add_candidate, is_allowed_bplatz_url, request_bplatz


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

    def test_discovery_drops_external_product_links(self):
        candidates, seen = [], set()
        add_candidate("https://evil.example/products/liquid-brun", "Liquid Brun", candidates, seen)
        add_candidate("https://bplatz.de/products/liquid-brun", "Liquid Brun", candidates, seen)
        self.assertEqual(candidates, ["https://bplatz.de/products/liquid-brun"])


if __name__ == "__main__":
    unittest.main()
