from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from scrapers.bplatz.scraper import BplatzRateLimited, _search_report, discover


class BplatzRateLimitTests(unittest.TestCase):
    def test_discovery_stops_fallback_requests_after_429_and_preserves_retry_after(self):
        response_error = RuntimeError("blocked: HTTP 429: https://bplatz.de/search.json")
        response_error.retry_after_seconds = 60
        with patch("scrapers.bplatz.scraper.request_json", side_effect=response_error) as request:
            with self.assertRaises(BplatzRateLimited) as raised:
                discover(Mock(), "Dior Sauvage")
        self.assertEqual(raised.exception.retry_after_seconds, 60)
        request.assert_called_once()

    def test_search_report_exposes_retry_after_without_claiming_verified_empty(self):
        response_error = RuntimeError("blocked: HTTP 429: https://bplatz.de/search.json")
        response_error.retry_after_seconds = 60
        with patch("scrapers.bplatz.scraper.request_json", side_effect=response_error):
            report = _search_report("Dior Sauvage")
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["verified"])
        self.assertFalse(report["details"]["verified_empty"])
        self.assertEqual(report["details"]["retry_after_seconds"], 60)


if __name__ == "__main__":
    unittest.main()
