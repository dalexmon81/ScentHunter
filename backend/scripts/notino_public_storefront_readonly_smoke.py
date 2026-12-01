"""Read-only live smoke for the public Notino.fr discovery and exact-page fetch path.

Uses one configured query and fetches at most two exact product pages. It never
opens a database connection, enqueues jobs, or imports CJ/VIV data.
"""
from __future__ import annotations

import asyncio
import json
import os

from app.connectors.notino_public import NotinoPublicStorefrontConnector
from scrapers.notino import scraper


MAX_PRODUCTS = 2


def main() -> int:
    queries = [
        item.strip()
        for item in os.environ.get("SCENTHUNTER_DISCOVERY_QUERIES_NOTINO", "").split(";")
        if item.strip()
    ]
    if len(queries) != 1:
        raise RuntimeError("Read-only Notino smoke requires exactly one public search query")

    old_limits = (scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT)
    scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT = 8, 8, 0
    try:
        connector = NotinoPublicStorefrontConnector()
        products = asyncio.run(connector.discover_products(limit=MAX_PRODUCTS))
        if len(products) > MAX_PRODUCTS:
            raise RuntimeError("Read-only Notino smoke exceeded its two-product cap")

        reports = []
        verified = 0
        for product in products:
            try:
                raw = asyncio.run(connector.fetch_product(product.external_product_id))
                if raw is None:
                    reports.append({
                        "product_url": product.product_url,
                        "status": "not_found_or_unverified",
                    })
                    continue
                parsed = connector.parse_raw(raw)
                validation = connector.validate_offer(parsed)
                if validation.valid:
                    verified += 1
                reports.append({
                    "product_url": product.product_url,
                    "status": "verified" if validation.valid else "rejected",
                    "errors": list(validation.errors),
                    "price": parsed.get("price"),
                    "currency": parsed.get("currency"),
                    "currency_explicit": parsed.get("currency_explicit"),
                    "availability": parsed.get("availability"),
                    "size_ml": parsed.get("size_ml"),
                    "source": parsed.get("source"),
                    "observed_at": parsed.get("observed_at"),
                })
            except Exception as exc:
                reports.append({
                    "product_url": product.product_url,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                })
    finally:
        scraper.TIMEOUT, scraper.READER_TIMEOUT, scraper.RETRY_COUNT = old_limits

    summary = {
        "mode": "read_only_public_storefront",
        "database_touched": False,
        "queue_touched": False,
        "cj_feed_used": False,
        "queries": len(queries),
        "discovered": len(products),
        "max_product_pages": MAX_PRODUCTS,
        "verified_product_pages": verified,
        "reports": reports,
    }
    print("NOTINO_PUBLIC_STOREFRONT_READONLY_SMOKE=" + json.dumps(summary, sort_keys=True))
    if verified < 1:
        print("NOTINO_PUBLIC_STOREFRONT_READONLY_SMOKE_RESULT=FAIL")
        return 1
    print("NOTINO_PUBLIC_STOREFRONT_READONLY_SMOKE_RESULT=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
