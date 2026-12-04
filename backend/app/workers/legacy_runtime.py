"""Worker orchestration for the legacy-scraper connector adapters.

The existing retailer parsers remain unchanged. This module routes their
background discovery/fetch/refresh work through the catalog persistence gates.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select

from app.connectors.base import ConnectorUnavailable, DiscoveryPage
from app.discovery.dispatch import dispatch_discovered_products
from app.extraction.product import extract_offer_records, extract_price_stock_observation
from app.connectors.registry import (
    PersistenceStrategy,
    build_store_connector,
    resolve_connector_registration,
)
from app.models import Offer, Store
from app.monitoring.connector_health import record_connector_failure, record_connector_success
from app.offers.ingestion import persist_connector_record
from app.pricing.offer_refresh import refresh_offer_observation
from app.workers import notino_runtime
from app.repositories.ingestion_runs import (
    finish_ingestion_run,
    record_ingestion_progress,
    start_ingestion_run,
)
from app.workers.queueing import enqueue_discovery, enqueue_offer_fetch
from app.workers.runtime import register_handler


def _store_id(payload: Mapping[str, Any]) -> UUID:
    try:
        return UUID(str(payload["store_id"]))
    except (KeyError, TypeError, ValueError):
        raise ValueError("store_id must be a valid UUID") from None


def _active_store(store_id: UUID) -> tuple[Store, str]:
    with notino_runtime._sessions()() as session:
        store = session.get(Store, store_id)
        if store is None or store.status != "active":
            raise ValueError("store_id must identify an active catalog store")
        registration = resolve_connector_registration(store.slug)
        if registration.persistence_strategy is PersistenceStrategy.NOTINO_FEED:
            raise ValueError("Notino must use its dedicated feed worker runtime")
        return store, registration.connector_key


def _connector_for(store_slug: str):
    return build_store_connector(store_slug)



def _persist_record_for_store(session, *, store: Store, connector, raw_record: dict, matcher):
    """Select persistence by exact store registration; Bplatz cannot fall through."""
    registration = resolve_connector_registration(store.slug)
    if registration.persistence_strategy is PersistenceStrategy.BPLATZ_PHASE2:
        from app.offers.bplatz_adapter import persist_bplatz_record

        parsed_record = connector.parse_raw(raw_record)
        if not isinstance(parsed_record, Mapping):
            raise TypeError("Bplatz parser must return a mapping")
        return persist_bplatz_record(
            session, store_id=store.id, raw_record=dict(parsed_record), matcher=matcher,
        )
    if registration.persistence_strategy is not PersistenceStrategy.SHARED:
        raise ValueError(
            f"persistence strategy {registration.persistence_strategy.value} "
            f"is not valid for the legacy worker"
        )
    return persist_connector_record(
        session, connector=connector, store_id=store.id,
        raw_record=raw_record, matcher=matcher,
    )


def handle_legacy_discovery(payload: Mapping[str, Any]) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, _ = _active_store(store_id)
    limit = int(payload.get("limit", 100))
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    cursor = payload.get("cursor")
    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id)

    connector = _connector_for(store.slug)
    try:
        page = asyncio.run(connector.discover_page(
            cursor=str(cursor) if cursor is not None else None,
            limit=limit,
        ))
        if not isinstance(page, DiscoveryPage):
            raise TypeError("connector.discover_page must return DiscoveryPage")
        products = page.items
        with notino_runtime._sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)

        # Do not pre-filter discoveries with a retailer-specific matcher.
        # All references proceed to the shared canonical matching/publication gate.
        dispatch = dispatch_discovered_products(
            store_id, page, cursor=str(cursor) if cursor is not None else None,
            limit=limit, enqueue_fetch=enqueue_offer_fetch,
            enqueue_next_page=enqueue_discovery,
        )
        queued = dispatch.fetch_jobs_queued
        next_cursor = dispatch.next_cursor
        errors = list(dispatch.errors)

        with notino_runtime._sessions()() as session, session.begin():
            record_ingestion_progress(
                session, run_id=run_id, products_discovered=len(products),
                error="; ".join(errors) if errors else None,
            )
            finish_ingestion_run(
                session, run_id=run_id, status="partial" if errors else "completed"
            )
        return {
            "status": "partial" if errors else "completed",
            "store": store.slug,
            "run_id": str(run_id),
            "products_discovered": len(products),
            "fetch_jobs_queued": queued,
            "next_cursor": next_cursor,
            "errors": errors,
        }
    except Exception as exc:
        with notino_runtime._sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            record_ingestion_progress(
                session, run_id=run_id, error=f"{type(exc).__name__}:{exc}"
            )
            finish_ingestion_run(session, run_id=run_id, status="failed")
        raise


def handle_legacy_fetch(payload: Mapping[str, Any]) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, _ = _active_store(store_id)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id)

    connector = _connector_for(store.slug)
    try:
        extracted_records = asyncio.run(extract_offer_records(connector, external_id))
        if not extracted_records:
            raise LookupError(f"{store.slug}_product_not_found")
        results = []
        with notino_runtime._sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
            matcher = notino_runtime._matcher()
            created = updated = rejected = 0
            for extracted in extracted_records:
                record = dict(extracted.raw_payload)
                record["_connector_provenance"] = extracted.provenance.as_dict()
                existing = session.scalar(
                    select(Offer.id).where(
                        Offer.store_id == store.id,
                        Offer.external_product_id == extracted.external_product_id,
                    ).limit(1)
                )
                result = _persist_record_for_store(
                    session, store=store, connector=connector,
                    raw_record=record, matcher=matcher,
                )
                results.append(result)
                if result.status == "promoted" and existing is None:
                    created += 1
                elif result.status == "promoted":
                    updated += 1
                elif result.status == "rejected":
                    rejected += 1
            record_ingestion_progress(
                session, run_id=run_id, products_discovered=1,
                offers_created=created, offers_updated=updated,
                offers_rejected=rejected,
                error=";".join(item.reason for item in results if item.reason) or None,
            )
            all_promoted = created + updated == len(results)
            finish_ingestion_run(
                session, run_id=run_id,
                status="completed" if all_promoted else "partial",
            )
        first = results[0]
        return {
            "status": first.status if len(results) == 1 else (
                "completed" if all_promoted else "partial"
            ),
            "store": store.slug,
            "run_id": str(run_id),
            "offer_id": str(first.offer_id) if first.offer_id else None,
            "product_variant_id": str(first.product_variant_id) if first.product_variant_id else None,
            "reason": first.reason,
            "offers_processed": len(results),
            "results": [
                {
                    "external_product_id": item.raw_payload.get("external_product_id"),
                    "status": result.status,
                    "offer_id": str(result.offer_id) if result.offer_id else None,
                    "product_variant_id": str(result.product_variant_id) if result.product_variant_id else None,
                    "reason": result.reason,
                }
                for item, result in zip(extracted_records, results)
            ],
        }
    except Exception as exc:
        with notino_runtime._sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            record_ingestion_progress(
                session, run_id=run_id, offers_rejected=1,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="partial")
        raise


def handle_legacy_refresh(payload: Mapping[str, Any]) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, _ = _active_store(store_id)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id)

    connector = _connector_for(store.slug)
    try:
        observation = asyncio.run(extract_price_stock_observation(connector, external_id))
        raw_record = observation.get("raw_record")
        parsed = connector.parse_raw(raw_record if isinstance(raw_record, Mapping) else observation)
        if parsed.get("currency_explicit") is not True:
            raise ValueError("currency_not_explicit_in_retailer_source")
        if not connector.validate_offer(parsed).valid:
            raise ValueError("refreshed_offer_failed_validation")
        with notino_runtime._sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
            offer = session.scalar(select(Offer).where(
                Offer.store_id == store_id,
                Offer.status == "active",
                or_(Offer.external_product_id == external_id, Offer.url == external_id),
            ).order_by(Offer.captured_at.desc()).limit(1))
            if offer is None:
                raise LookupError("active_offer_not_found_for_refresh")
            refresh_offer_observation(
                session, offer_id=offer.id,
                observation={
                    "price": parsed.get("price"),
                    "currency": parsed.get("currency"),
                    "availability": parsed.get("availability"),
                    "product_url": parsed.get("product_url"),
                    "url": parsed.get("url"),
                    "captured_at": observation.get("captured_at"),
                    "raw_record": dict(raw_record) if isinstance(raw_record, Mapping) else dict(observation),
                },
                source=str(parsed.get("source") or f"{connector.store_key}_legacy_scraper"),
                currency_explicit=parsed.get("currency_explicit") is True,
            )
            record_ingestion_progress(session, run_id=run_id, offers_updated=1)
            finish_ingestion_run(session, run_id=run_id, status="completed")
        return {"status": "refreshed", "store": store.slug, "run_id": str(run_id)}
    except Exception as exc:
        with notino_runtime._sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            record_ingestion_progress(
                session, run_id=run_id, offers_rejected=1,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="partial")
        raise


def _dispatch(stage: str, payload: Mapping[str, Any]):
    store_id = _store_id(payload)
    with notino_runtime._sessions()() as session:
        store = session.get(Store, store_id)
        slug = store.slug if store is not None else None
    if slug == "notino-fr":
        handler = {
            "discover": notino_runtime.handle_notino_discovery,
            "fetch": notino_runtime.handle_notino_fetch,
            "refresh": notino_runtime.handle_notino_refresh,
        }[stage]
        return handler(payload)
    if stage == "discover":
        return handle_legacy_discovery(payload)
    if stage == "fetch":
        return handle_legacy_fetch(payload)
    return handle_legacy_refresh(payload)


def register_catalog_handlers() -> None:
    """Register dispatchers while preserving the dedicated Notino implementation."""
    register_handler("discover", lambda payload: _dispatch("discover", payload))
    register_handler("fetch", lambda payload: _dispatch("fetch", payload))
    register_handler("refresh", lambda payload: _dispatch("refresh", payload))
