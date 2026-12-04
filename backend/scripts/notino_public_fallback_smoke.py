#!/usr/bin/env python3
"""Read-only live smoke test for the Notino public storefront fallback.

This script deliberately bypasses the CJ feed and never writes to any database.
It prints structured diagnostics for a small fixed set of real product queries.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from app.connectors.notino_public import NotinoPublicStorefrontConnector
from scrapers.notino import scraper


QUERIES = (
    "French Avenue Liquid Brun Eau de Parfum",
    "Dior Sauvage Eau de Parfum",
    "Bleu de Chanel Eau de Parfum",
    "Yves Saint Laurent Y Eau de Parfum",
    "Acqua di Gio Profondo Eau de Parfum",
)


def compact_offer(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": row.get("name"),
        "brand": row.get("brand"),
        "price": row.get("price"),
        "currency": row.get("currency"),
        "size_ml": row.get("size_ml"),
        "concentration": row.get("concentration"),
        "availability": row.get("availability"),
        "url": row.get("url"),
        "source": row.get("offer_source"),
    }


def main() -> int:
    reports = []
    verified_count = 0
    for query in QUERIES:
        try:
            raw_rows, diagnostics = scraper._search_public(query)
            rows = [
                offer
                for raw in raw_rows
                if isinstance(raw, dict)
                for offer in [scraper._normalise_public_offer(raw, query)]
                if offer is not None
            ]
            verified_count += bool(rows)
            reports.append({
                "query": query,
                "verified_offers": len(rows),
                "offers": [compact_offer(row) for row in rows[:2]],
                "discovery": diagnostics,
            })
        except Exception as exc:  # diagnostics must retain per-query failures
            reports.append({
                "query": query,
                "verified_offers": 0,
                "error": f"{type(exc).__name__}: {exc}",
            })

    direct_connector_report: dict[str, Any] = {}
    direct_connector = NotinoPublicStorefrontConnector()
    try:
        rows, diagnostics = direct_connector._discover_query("Dior Sauvage Eau de Parfum")
        direct_connector_report["discovery"] = {
            "candidate_count": len(rows),
            "direct": diagnostics.get("direct", []),
            "reader_fallback_used": bool(diagnostics.get("reader")),
        }
    except Exception as exc:
        direct_connector_report["discovery_error"] = f"{type(exc).__name__}: {exc}"

    # Verify one exact product URL through the same direct-only fetch method
    # used by the active Catalog-First connector. This is read-only and bounded.
    known_url = "https://www.notino.fr/french-avenue/liquid-brun-eau-de-parfum-mixte/p-16289640/"
    try:
        row = direct_connector._fetch_sync(
            known_url,
            {
                "url": known_url,
                "name": "French Avenue Liquid Brun Eau de Parfum",
                "brand": "French Avenue",
                "query": "French Avenue Liquid Brun Eau de Parfum",
            },
        )
        direct_connector_report["known_product_fetch"] = {
            "verified": isinstance(row, dict),
            "name": row.get("name") if isinstance(row, dict) else None,
            "brand": row.get("brand") if isinstance(row, dict) else None,
            "price": row.get("price") if isinstance(row, dict) else None,
            "currency": row.get("currency") if isinstance(row, dict) else None,
            "size_ml": row.get("size_ml") if isinstance(row, dict) else None,
            "concentration": row.get("concentration") if isinstance(row, dict) else None,
            "availability": row.get("availability") if isinstance(row, dict) else None,
            "sku_present": bool(row.get("sku")) if isinstance(row, dict) else False,
            "gtin_present": bool(row.get("gtin")) if isinstance(row, dict) else False,
        }
    except Exception as exc:
        direct_connector_report["known_product_fetch_error"] = f"{type(exc).__name__}: {exc}"

    direct_discovery_ok = bool(
        direct_connector_report.get("discovery", {}).get("candidate_count", 0)
    )
    direct_fetch_ok = bool(
        direct_connector_report.get("known_product_fetch", {}).get("verified")
    )
    direct_acceptance_passed = direct_discovery_ok and direct_fetch_ok

    result = {
        "mode": "read_only_public_storefront",
        "database_touched": False,
        "cj_feed_used": False,
        "active_direct_connector": direct_connector_report,
        "direct_acceptance_passed": direct_acceptance_passed,
        "queries": len(QUERIES),
        "queries_with_verified_offers": verified_count,
        "reports": reports,
    }
    print("NOTINO_PUBLIC_FALLBACK_SMOKE=" + json.dumps(result, ensure_ascii=False), flush=True)
    # Reader-backed observations are diagnostic only. The active direct-only
    # connector must independently discover and fetch a product to pass.
    return 0 if direct_acceptance_passed else 1


if __name__ == "__main__":
    sys.exit(main())
