from __future__ import annotations

import asyncio
import json

from app.connectors.notino_public import NotinoPublicStorefrontConnector


async def main() -> int:
    connector = NotinoPublicStorefrontConnector(
        queries=("Dior Sauvage",),
        cache_ttl_seconds=0,
        min_request_interval_seconds=2.0,
        timeout_seconds=10.0,
    )
    try:
        products = await connector.discover_products(limit=3)
        if not products:
            print("NOTINO_PUBLIC_ACCEPTANCE=NO_PRODUCTS_DISCOVERED")
            return 2
        raw = await connector.fetch_product(products[0].external_product_id)
        if not raw:
            print("NOTINO_PUBLIC_ACCEPTANCE=PRODUCT_PAGE_NOT_PARSED")
            return 3
        normalized = connector.parse_raw(raw)
        validation = connector.validate_offer(normalized)
        report = {
            "source": "notino_public_storefront",
        "discovered": len(products),
            "sample_product": products[0].product_url,
            "name_present": bool(normalized.get("raw_name")),
            "brand_present": bool(normalized.get("brand_raw")),
            "price_present": bool(normalized.get("price")),
            "currency_explicit": normalized.get("currency_explicit") is True,
            "availability": normalized.get("availability"),
            "gtin_present": bool(normalized.get("gtin")),
            "size_ml": normalized.get("size_ml"),
            "valid_offer": validation.valid,
            "validation_errors": list(validation.errors),
        }
        print("NOTINO_PUBLIC_ACCEPTANCE=" + json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 0 if validation.valid else 4
    except Exception as exc:
        print("NOTINO_PUBLIC_ACCEPTANCE=FAILED " + type(exc).__name__ + ": " + str(exc))
        return 5


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
