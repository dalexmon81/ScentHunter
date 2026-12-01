"""Bounded production Notino public-storefront pilot.

Fetches at most two products from the configured public Notino.fr search seed
and persists them through the shared Catalog-First validation/matching path.
It does not enqueue jobs, import CJ/VIV data, or alter existing queue rows.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.notino_public import NotinoPublicStorefrontConnector
from app.db import make_engine
from app.matching.legacy_fallback import build_legacy_matcher
from app.models import Store
from app.offers.ingestion import persist_connector_record
from app.search.catalog import _eligible_offer_rows, search_catalog


MAX_PRODUCTS = 2


def main() -> int:
    authorization = "I_AUTHORIZE_ONE_NOTINO_DISCOVERY_AND_MAX_TWO_FETCHES"
    if os.environ.get("SCENTHUNTER_AUTHORIZE_NOTINO_PUBLIC_PILOT") != authorization:
        raise RuntimeError(
            "Notino production pilot is disabled unless the exact bounded-pilot authorization is set"
        )

    queries = [
        item.strip()
        for item in os.environ.get("SCENTHUNTER_DISCOVERY_QUERIES_NOTINO", "").split(";")
        if item.strip()
    ]
    if len(queries) != 1:
        raise RuntimeError(
            "Phase 0 Notino pilot requires exactly one configured public-storefront query"
        )

    connector = NotinoPublicStorefrontConnector()
    products = asyncio.run(connector.discover_products(limit=MAX_PRODUCTS))
    if len(products) > MAX_PRODUCTS:
        raise RuntimeError("Notino public discovery exceeded the two-product pilot cap")

    # Read and validate every candidate before opening a database connection.
    # A storefront block, missing EUR evidence or ambiguous product page must
    # never leave partial production rows behind.
    verified_products = []
    preflight_outcomes: list[dict] = []
    for product in products:
        try:
            raw_record = asyncio.run(connector.fetch_product(product.external_product_id))
            if raw_record is None:
                preflight_outcomes.append({
                    "product_url": product.product_url,
                    "status": "not_found_or_unverified",
                })
                continue
            parsed = connector.parse_raw(raw_record)
            validation = connector.validate_offer(parsed)
            if not validation.valid:
                preflight_outcomes.append({
                    "product_url": product.product_url,
                    "status": "rejected",
                    "errors": list(validation.errors),
                })
                continue
            verified_products.append((product, dict(raw_record)))
        except Exception as exc:
            preflight_outcomes.append({
                "product_url": product.product_url,
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
            })

    if not verified_products:
        summary = {
            "query_count": len(queries),
            "discovered": len(products),
            "verified_product_pages": 0,
            "database_touched": False,
            "queue_touched": False,
            "outcomes": preflight_outcomes,
        }
        print("NOTINO_PUBLIC_STOREFRONT_PILOT=" + json.dumps(summary, sort_keys=True))
        raise RuntimeError(
            "Notino public storefront did not provide one fully verified product page; no database writes made"
        )

    matcher_path = Path(__file__).resolve().parents[1] / "product_catalog.json"
    matcher = build_legacy_matcher(matcher_path)
    engine = make_engine()
    outcomes: list[dict] = []
    try:
        with Session(engine) as session:
            store = session.scalar(
                select(Store).where(Store.slug == "notino-fr", Store.status == "active")
            )
            if store is None:
                raise RuntimeError("Active Notino.fr store is missing from the PostgreSQL catalog")
            store_id = store.id

        for product, raw_record in verified_products:
            try:
                with Session(engine) as session, session.begin():
                    result = persist_connector_record(
                        session,
                        connector=connector,
                        store_id=store_id,
                        raw_record=raw_record,
                        matcher=matcher,
                    )
                    outcomes.append({
                        "product_url": product.product_url,
                        "status": result.status,
                        "reason": result.reason,
                        "offer_id": str(result.offer_id) if result.offer_id else None,
                        "product_variant_id": (
                            str(result.product_variant_id) if result.product_variant_id else None
                        ),
                    })
            except Exception as exc:
                outcomes.append({
                    "product_url": product.product_url,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                })

        now = datetime.now(timezone.utc)
        with Session(engine) as session:
            eligible_ids = {
                str(offer.id) for offer, store, raw in _eligible_offer_rows(session, now)
                if store.slug == "notino-fr" and offer.source == "notino_public_storefront"
            }
            published_ids = {
                item["offer_id"] for item in outcomes
                if item.get("offer_id") and item["status"] == "promoted"
            }
            publishable = len(eligible_ids.intersection(published_ids))
            pilot_urls = {
                item["product_url"] for item in outcomes
                if item.get("product_url") and item["status"] == "promoted"
            }
            search_result = search_catalog(session, "Dior Sauvage", now=now)
            visible_urls = {
                offer.get("product_url")
                for product in search_result.get("results", [])
                for offer in product.get("offers", [])
                if offer.get("product_url") in pilot_urls
            }
            catalog_search_visible = len(visible_urls)

        summary = {
            "query_count": len(queries),
            "discovered": len(products),
            "verified_product_pages": len(verified_products),
            "promoted": sum(item["status"] == "promoted" for item in outcomes),
            "publishable": publishable,
            "catalog_search_visible": catalog_search_visible,
            "preflight_outcomes": preflight_outcomes,
            "outcomes": outcomes,
        }
        print("NOTINO_PUBLIC_STOREFRONT_PILOT=" + json.dumps(summary, sort_keys=True))
        if publishable < 1 or catalog_search_visible < 1:
            raise RuntimeError(
                "Bounded Notino pilot did not produce one publishable offer visible in canonical catalog search"
            )
        print("NOTINO_PUBLIC_STOREFRONT_PILOT_RESULT=PASS")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
