from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from app.workers import postgres_worker


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement):
        return _Result(self.rows)


class PostgresWorkerRefreshSchedulerTests(unittest.TestCase):
    def test_only_public_storefront_notino_offers_are_scheduled(self):
        notino_store = uuid4()
        bplatz_store = uuid4()
        direct_url = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/"
        rows = [
            ("notino-fr", notino_store, "CHDSVGM_AEDP10", direct_url, "authorized_cj_feed"),
            ("notino-fr", notino_store, direct_url, direct_url, "notino_public_storefront"),
            ("bplatz", bplatz_store, "3348901368247", "https://www.bplatz.nl/dior-sauvage/p-1", "legacy_scraper"),
        ]
        factory = lambda: _Session(rows)
        with patch.dict("os.environ", {"SCENTHUNTER_ACTIVE_OFFER_REFRESH_ENABLED": "1"}):
            with patch.object(postgres_worker, "enqueue_offer_refresh") as enqueue:
                postgres_worker._schedule_active_offer_refresh(factory)
        self.assertEqual(enqueue.call_count, 2)
        enqueue.assert_any_call(notino_store, direct_url)
        enqueue.assert_any_call(bplatz_store, "https://www.bplatz.nl/dior-sauvage/p-1")


if __name__ == "__main__":
    unittest.main()
