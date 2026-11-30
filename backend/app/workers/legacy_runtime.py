"""Worker orchestration for the legacy-scraper connector adapters.

The existing retailer parsers remain unchanged. This module routes their
background discovery/fetch/refresh work through the catalog persistence gates.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select

from app.connectors.base import ConnectorUnavailable
from app.discovery.dispatch import dispatch_discovered_products
from app.extraction.product import extract_product_record, extract_price_stock_observation
from app.connectors.legacy_scrapers import (
    build_legacy_connector,
    connector_key_for_store_slug,
)
from app.models import ExtractionRun, Offer, Store, StoreProduct
from app.monitoring.connector_health import record_connector_failure, record_connector_success
from app.offers.ingestion import persist_connector_record
from app.offers.persistence import ensure_store_product_identity
from app.pricing.offer_refresh import refresh_offer_observation
from app.workers import notino_runtime
from app.repositories.ingestion_runs import (
    finish_discovery_run,
    finish_extraction_run,
    finish_ingestion_run,
    record_ingestion_progress,
    start_discovery_run,
    start_extraction_run,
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
        connector_key = connector_key_for_store_slug(store.slug)
        if connector_key is None:
            raise ValueError(f"no legacy scraper connector is registered for store {store.slug}")
        return store, connector_key


def _connector_for(store_slug: str):
    connector_key = connector_key_for_store_slug(store_slug)
    if connector_key is None:
        raise ValueError(f"unsupported legacy store slug: {store_slug}")
    return build_legacy_connector(connector_key)


def _extraction_evidence(raw_record: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    encoded = json.dumps(dict(raw_record), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    allowed = ("title", "name", "brand", "brand_raw", "gtin", "sku", "size_ml", "concentration", "product_url", "url")
    fields = {
        key: value for key in allowed
        if isinstance((value := raw_record.get(key)), (str, int, float, bool)) or value is None
    }
    return digest, fields


def handle_legacy_discovery(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, connector_key = _active_store(store_id)
    limit = int(payload.get("limit", 100))
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    cursor = payload.get("cursor")
    if cursor is not None and not str(cursor).isdigit():
        raise ValueError("cursor must be a non-negative integer")

    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id, job_id=job_id, attempt_number=(attempt_number if attempt_number is not None else 1) if job_id is not None else None)
        discovery_run_id = start_discovery_run(
            session, store_id=store_id, ingestion_run_id=run_id,
            discovery_method=connector_key,
        )

    try:
        connector = build_legacy_connector(connector_key)
        products = asyncio.run(connector.discover_products(
            cursor=str(cursor) if cursor is not None else None,
            limit=limit,
        ))
        products_new = 0
        products_existing = 0
        with notino_runtime._sessions()() as session, session.begin():
            for product in products:
                existing_product_id = session.scalar(select(StoreProduct.id).where(
                    StoreProduct.store_id == store_id,
                    StoreProduct.external_product_id == product.external_product_id,
                ).limit(1))
                raw_payload = dict(product.raw_payload)
                raw_payload["product_url"] = product.product_url
                ensure_store_product_identity(
                    session, store_id=store_id,
                    external_product_id=product.external_product_id,
                    raw_payload=raw_payload,
                )
                if existing_product_id is None:
                    products_new += 1
                else:
                    products_existing += 1
        with notino_runtime._sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)

        # Do not pre-filter discoveries with a retailer-specific matcher.
        # All references proceed to the shared canonical matching/publication gate.
        dispatch = dispatch_discovered_products(
            store_id, products, cursor=str(cursor) if cursor is not None else None,
            limit=limit, enqueue_fetch=enqueue_offer_fetch,
            enqueue_next_page=enqueue_discovery,
            discovery_batch_id=str(payload.get("discovery_batch_id") or job_id or "") or None,
        )
        queued = dispatch.fetch_jobs_queued
        next_cursor = dispatch.next_cursor
        errors = list(dispatch.errors)

        with notino_runtime._sessions()() as session, session.begin():
            discovery_status = "partial" if errors else "completed"
            finish_discovery_run(
                session, run_id=discovery_run_id, status=discovery_status,
                products_seen=len(products), products_new=products_new,
                products_existing=products_existing,
                error="; ".join(errors) if errors else None,
            )
            record_ingestion_progress(
                session, run_id=run_id, products_discovered=len(products),
                error="; ".join(errors) if errors else None,
            )
            finish_ingestion_run(
                session, run_id=run_id, status=discovery_status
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
            finish_discovery_run(
                session, run_id=discovery_run_id, status="failed", pages_scanned=0,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="failed")
        raise


def handle_legacy_fetch(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, connector_key = _active_store(store_id)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id, job_id=job_id, attempt_number=(attempt_number if attempt_number is not None else 1) if job_id is not None else None)
        store_product = session.scalar(select(StoreProduct).where(
            StoreProduct.store_id == store_id,
            StoreProduct.external_product_id == external_id,
        ).limit(1))
        extraction_run_id = None
        if store_product is not None and store_product.canonical_url:
            extraction_run_id = start_extraction_run(
                session, store_id=store_id, ingestion_run_id=run_id,
                store_product_id=store_product.id,
                requested_url=store_product.canonical_url,
                parser_version=f"{connector_key}-connector-v1",
            )

    try:
        connector = build_legacy_connector(connector_key)
        extracted = asyncio.run(extract_product_record(connector, external_id))
        record = extracted.raw_payload if extracted is not None else None
        if not isinstance(record, Mapping):
            with notino_runtime._sessions()() as session, session.begin():
                if extraction_run_id is not None:
                    finish_extraction_run(
                        session, run_id=extraction_run_id, status="rejected",
                        error_code="product_not_found",
                        error_detail=f"{store.slug} product parser returned no product",
                    )
            raise LookupError(f"{store.slug}_product_not_found")
        with notino_runtime._sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
            existing_offer_id = session.scalar(select(Offer.id).where(
                Offer.store_id == store_id,
                Offer.external_product_id == external_id,
            ).limit(1))
            result = persist_connector_record(
                session, connector=connector, store_id=store_id,
                raw_record=dict(record), matcher=notino_runtime._matcher(), job_id=job_id,
                event_idempotency_key=payload.get("event_idempotency_key"),
            )
            active_extraction_run_id = extraction_run_id
            if active_extraction_run_id is None:
                direct_url = record.get("product_url") or record.get("url")
                if isinstance(direct_url, str) and direct_url.startswith(("https://", "http://")):
                    active_extraction_run_id = start_extraction_run(
                        session, store_id=store_id, ingestion_run_id=run_id,
                        requested_url=direct_url,
                        parser_version=f"{connector_key}-connector-v1",
                    )
            if active_extraction_run_id is not None:
                digest, fields = _extraction_evidence(record)
                finish_extraction_run(
                    session, run_id=active_extraction_run_id, status="completed",
                    response_sha256=digest, extracted_fields=fields,
                )
            promoted = result.status == "promoted"
            record_ingestion_progress(
                session, run_id=run_id, products_discovered=1,
                offers_created=1 if promoted and not result.replayed and existing_offer_id is None else 0,
                offers_updated=1 if promoted and not result.replayed and existing_offer_id is not None else 0,
                offers_rejected=1 if result.status == "rejected" else 0,
            )
            finish_ingestion_run(
                session, run_id=run_id,
                status="completed" if result.status == "promoted" else "partial",
            )
        return {
            "status": result.status,
            "store": store.slug,
            "run_id": str(run_id),
            "offer_id": str(result.offer_id) if result.offer_id else None,
            "product_variant_id": str(result.product_variant_id) if result.product_variant_id else None,
            "reason": result.reason,
        }
    except Exception as exc:
        with notino_runtime._sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            if extraction_run_id is not None:
                extraction = session.get(ExtractionRun, extraction_run_id)
                if extraction is not None and extraction.status == "running":
                    finish_extraction_run(
                        session, run_id=extraction_run_id, status="failed",
                        error_code=type(exc).__name__, error_detail=str(exc),
                    )
            record_ingestion_progress(
                session, run_id=run_id, offers_rejected=1,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="partial")
        raise


def handle_legacy_refresh(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    store_id = _store_id(payload)
    store, connector_key = _active_store(store_id)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with notino_runtime._sessions()() as session, session.begin():
        run_id = start_ingestion_run(session, store_id=store_id, job_id=job_id, attempt_number=(attempt_number if attempt_number is not None else 1) if job_id is not None else None)

    try:
        connector = build_legacy_connector(connector_key)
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
                job_id=job_id,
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


def _dispatch(stage: str, payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None):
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
        kwargs = {}
        if job_id is not None:
            kwargs["job_id"] = job_id
        if attempt_number is not None:
            kwargs["attempt_number"] = attempt_number
        return handler(payload, **kwargs)
    kwargs = {}
    if job_id is not None:
        kwargs["job_id"] = job_id
    if attempt_number is not None:
        kwargs["attempt_number"] = attempt_number
    if stage == "discover":
        return handle_legacy_discovery(payload, **kwargs)
    if stage == "fetch":
        return handle_legacy_fetch(payload, **kwargs)
    return handle_legacy_refresh(payload, **kwargs)


def register_catalog_handlers() -> None:
    """Register dispatchers while preserving the dedicated Notino implementation."""
    register_handler("discover", lambda payload, *, job_id=None, attempt_number=None: _dispatch("discover", payload, job_id=job_id, attempt_number=attempt_number))
    register_handler("fetch", lambda payload, *, job_id=None, attempt_number=None: _dispatch("fetch", payload, job_id=job_id, attempt_number=attempt_number))
    register_handler("refresh", lambda payload, *, job_id=None, attempt_number=None: _dispatch("refresh", payload, job_id=job_id, attempt_number=attempt_number))
