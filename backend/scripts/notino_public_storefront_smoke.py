#!/usr/bin/env python3
"""Read-only end-to-end smoke for the production Notino public connector.

Runs bounded public discovery and re-fetches each exact Notino product page.
No database, queue, CJ/VIV feed or API.SH access is used.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from app.connectors.notino_public import NotinoPublicStorefrontConnector


QUERIES = (
    "French Avenue Liquid Brun Eau de Parfum",
    "Dior Sauvage Eau de Parfum",
    "Bleu de Chanel Eau de Parfum",
    "Yves Saint Laurent Y Eau de Parfum",
    "Acqua di Gio Profondo Eau de Parfum",
)


def compact(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": record.get("title"),
        "brand": record.get("brand"),
        "price": record.get("price"),
        "currency": record.get("currency"),
        "size_ml": record.get("size_ml"),
        "availability": record.get("availability"),
        "url": record.get("product_url"),
        "source": record.get("source"),
    }


def main() -> int:
    reports = []
    queries_with_valid_pages = 0
    original = {
        key: os.environ.get(key)
        for key in ("SCENTHUNTER_DISCOVERY_QUERIES_NOTINO",)
    }
    try:
        # Keep each query independent and tightly bounded. The connector's
        # discovery makes at most one storefront search and two page checks.
        from scrapers.notino import scraper
        old_limits = (scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT)
        scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT = 8, 8, 0
        try:
            for query in QUERIES:
                os.environ["SCENTHUNTER_DISCOVERY_QUERIES_NOTINO"] = query
                connector = NotinoPublicStorefrontConnector(cache_ttl_seconds=0)
                try:
                    discovered = asyncio.run(connector.discover_products(limit=2))
                    verified = []
                    for product in discovered[:2]:
                        record = asyncio.run(connector.fetch_product(product.external_product_id))
                        if not isinstance(record, dict):
                            continue
                        parsed = connector.parse_raw(record)
                        validation = connector.validate_offer(parsed)
                        if validation.valid:
                            verified.append(compact(record))
                    queries_with_valid_pages += bool(verified)
                    reports.append({
                        "query": query,
                        "discovered": len(discovered),
                        "verified_product_pages": len(verified),
                        "offers": verified,
                    })
                except Exception as exc:
                    reports.append({
                        "query": query,
                        "discovered": 0,
                        "verified_product_pages": 0,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
        finally:
            scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT = old_limits
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    result = {
        "mode": "read_only_public_storefront_discovery_and_product_fetch",
        "database_touched": False,
        "queue_touched": False,
        "cj_feed_used": False,
        "apish_used": False,
        "queries": len(QUERIES),
        "queries_with_verified_product_pages": queries_with_valid_pages,
        "reports": reports,
    }
    print("NOTINO_PUBLIC_CONNECTOR_SMOKE=" + json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if queries_with_valid_pages else 1


if __name__ == "__main__":
    sys.exit(main())
