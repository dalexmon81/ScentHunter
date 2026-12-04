#!/usr/bin/env python3
"""Fast, read-only acceptance probe for the active direct-only Notino connector."""
from __future__ import annotations

import json
import sys
from typing import Any

from app.connectors.notino_public import NotinoPublicStorefrontConnector


def compact(row: Any) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    return {
        "name": row.get("name"),
        "brand": row.get("brand"),
        "price": row.get("price"),
        "currency": row.get("currency"),
        "size_ml": row.get("size_ml"),
        "concentration": row.get("concentration"),
        "availability": row.get("availability"),
        "sku_present": bool(row.get("sku")),
        "gtin_present": bool(row.get("gtin")),
    }


def main() -> int:
    connector = NotinoPublicStorefrontConnector()
    result: dict[str, Any] = {
        "mode": "read_only_direct_storefront",
        "database_touched": False,
        "cj_feed_used": False,
        "reader_fallback_used": False,
    }

    try:
        candidates, diagnostics = connector._discover_query("Dior Sauvage Eau de Parfum")
        result["discovery"] = {
            "candidate_count": len(candidates),
            "direct": diagnostics.get("direct", []),
        }
    except Exception as exc:
        candidates = []
        result["discovery_error"] = f"{type(exc).__name__}: {exc}"

    known_url = "https://www.notino.fr/french-avenue/liquid-brun-eau-de-parfum-mixte/p-16289640/"
    try:
        fetched = connector._fetch_sync(
            known_url,
            {
                "url": known_url,
                "name": "French Avenue Liquid Brun Eau de Parfum",
                "brand": "French Avenue",
                "query": "French Avenue Liquid Brun Eau de Parfum",
            },
        )
        result["known_product_fetch"] = compact(fetched)
        fetch_ok = isinstance(fetched, dict)
    except Exception as exc:
        fetch_ok = False
        result["known_product_fetch_error"] = f"{type(exc).__name__}: {exc}"

    result["direct_acceptance_passed"] = bool(candidates) and fetch_ok
    print("NOTINO_PUBLIC_FALLBACK_SMOKE=" + json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["direct_acceptance_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
