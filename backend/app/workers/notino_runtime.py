"""Notino feed handlers for the catalog-first background worker."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db import make_engine
from app.models import ExtractionRun, Offer, Store, StoreProduct
from app.connectors.base import ConnectorUnavailable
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
from app.connectors.notino_feed import NotinoAffiliateFeedConnector
from app.discovery.dispatch import dispatch_discovered_products
from app.extraction.product import extract_product_record, extract_price_stock_observation
from app.offers.ingestion import persist_connector_record
from app.matching.legacy_fallback import LegacyOfferMatcher, build_legacy_matcher
from app.monitoring.connector_health import record_connector_failure, record_connector_success
from app.pricing.offer_refresh import refresh_offer_observation
from app.offers.persistence import ensure_store_product_identity

_SESSION_FACTORY = None
_CONNECTOR: NotinoAffiliateFeedConnector | None = None
_MATCHER: LegacyOfferMatcher | None = None


def _sessions():
    global _SESSION_FACTORY
    if _SESSION_FACTORY is None:
        _SESSION_FACTORY = sessionmaker(bind=make_engine(), expire_on_commit=False)
    return _SESSION_FACTORY


def _connector() -> NotinoAffiliateFeedConnector:
    global _CONNECTOR
    if _CONNECTOR is None:
        _CONNECTOR = NotinoAffiliateFeedConnector()
    return _CONNECTOR


def _matcher() -> LegacyOfferMatcher:
    """Load the read-only legacy matcher through the isolated matching adapter."""
    global _MATCHER
    if _MATCHER is None:
        catalog_path = Path(__file__).resolve().parents[2] / "product_catalog.json"
        _MATCHER = build_legacy_matcher(catalog_path)
    return _MATCHER


def _store_id(payload: Mapping[str, Any]) -> UUID:
    try:
        return UUID(str(payload["store_id"]))
    except (KeyError, TypeError, ValueError):
        raise ValueError("store_id must be a valid UUID") from None


def _active_notino_store(session, store_id: UUID) -> Store:
    store = session.get(Store, store_id)
    if store is None or store.slug != "notino-fr" or store.status != "active":
        raise ValueError("store_id must identify the active notino-fr catalog store")
    return store


def _extraction_evidence(raw_record: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    encoded = json.dumps(dict(raw_record), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    allowed = ("title", "name", "brand", "gtin", "sku", "size_ml", "concentration", "product_url")
    fields = {
        key: value for key in allowed
        if isinstance((value := raw_record.get(key)), (str, int, float, bool)) or value is None
    }
    return digest, fields


def handle_notino_discovery(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    store_id = _store_id(payload)
    limit = int(payload.get("limit", 500))
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    cursor = payload.get("cursor")
    if cursor is not None and not str(cursor).isdigit():
        raise ValueError("cursor must be a non-negative integer")

    with _sessions()() as session, session.begin():
        _active_notino_store(session, store_id)
        run_id = start_ingestion_run(session, store_id=store_id, job_id=job_id, attempt_number=(attempt_number if attempt_number is not None else 1) if job_id is not None else None)
        discovery_run_id = start_discovery_run(
            session, store_id=store_id, ingestion_run_id=run_id,
            discovery_method="notino_authorized_cj_viv_feed",
        )

    try:
        connector = _connector()
        products = asyncio.run(
            connector.discover_products(
                cursor=str(cursor) if cursor is not None else None,
                limit=limit,
            )
        )
        products_new = 0
        products_existing = 0
        with _sessions()() as session, session.begin():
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
        with _sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
        # Discovery dispatch never filters on canonical matching. Every
        # reference reaches the shared fetch/offer gate for a consistent decision.
        dispatch = dispatch_discovered_products(
            store_id, products, cursor=str(cursor) if cursor is not None else None,
            limit=limit, enqueue_fetch=enqueue_offer_fetch,
            enqueue_next_page=enqueue_discovery,
            discovery_batch_id=str(payload.get("discovery_batch_id") or job_id or "") or None,
        )
        queued = dispatch.fetch_jobs_queued
        next_cursor = dispatch.next_cursor
        errors = list(dispatch.errors)

        with _sessions()() as session, session.begin():
            discovery_status = "partial" if errors else "completed"
            finish_discovery_run(
                session, run_id=discovery_run_id, status=discovery_status,
                products_seen=len(products), products_new=products_new,
                products_existing=products_existing,
                error="; ".join(errors) if errors else None,
            )
            record_ingestion_progress(
                session,
                run_id=run_id,
                products_discovered=len(products),
                error="; ".join(errors) if errors else None,
            )
            finish_ingestion_run(
                session,
                run_id=run_id,
                status=discovery_status,
            )
        return {
            "status": "partial" if errors else "completed",
            "run_id": str(run_id),
            "products_discovered": len(products),
            "fetch_jobs_queued": queued,
            "products_not_queued": len(products) - queued,
            "next_cursor": next_cursor,
            "errors": errors,
        }
    except Exception as exc:
        with _sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            record_ingestion_progress(
                session, run_id=run_id,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_discovery_run(
                session, run_id=discovery_run_id, status="failed", pages_scanned=0,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="failed")
        raise


def handle_notino_fetch(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    store_id = _store_id(payload)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with _sessions()() as session, session.begin():
        _active_notino_store(session, store_id)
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
                parser_version="notino-feed-connector-v1",
            )

    try:
        extracted = asyncio.run(extract_product_record(_connector(), external_id))
        raw_record = extracted.raw_payload if extracted is not None else None
        with _sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
        if raw_record is None:
            with _sessions()() as session, session.begin():
                if extraction_run_id is not None:
                    finish_extraction_run(
                        session, run_id=extraction_run_id, status="rejected",
                        error_code="product_not_found",
                        error_detail="Notino feed snapshot did not contain the requested retailer product",
                    )
                record_ingestion_progress(
                    session, run_id=run_id, products_discovered=1,
                    offers_rejected=1, error="notino_offer_not_found_in_latest_feed_snapshot",
                )
                finish_ingestion_run(session, run_id=run_id, status="partial")
            return {"status": "not_found", "run_id": str(run_id), "external_product_id": external_id}

        with _sessions()() as session, session.begin():
            store = _active_notino_store(session, store_id)
            existing = session.scalar(
                select(Offer.id).where(
                    Offer.store_id == store.id,
                    Offer.external_product_id == external_id,
                ).limit(1)
            )
            result = persist_connector_record(
                session,
                connector=_connector(),
                store_id=store.id,
                raw_record=dict(raw_record),
                matcher=_matcher(),
                job_id=job_id,
                event_idempotency_key=payload.get("event_idempotency_key"),
            )
            active_extraction_run_id = extraction_run_id
            if active_extraction_run_id is None:
                direct_url = raw_record.get("product_url")
                if isinstance(direct_url, str) and direct_url.startswith(("https://", "http://")):
                    active_extraction_run_id = start_extraction_run(
                        session, store_id=store_id, ingestion_run_id=run_id,
                        requested_url=direct_url,
                        parser_version="notino-feed-connector-v1",
                    )
            if active_extraction_run_id is not None:
                digest, fields = _extraction_evidence(raw_record)
                finish_extraction_run(
                    session, run_id=active_extraction_run_id, status="completed",
                    response_sha256=digest, extracted_fields=fields,
                )
            promoted = result.status == "promoted"
            record_ingestion_progress(
                session,
                run_id=run_id,
                products_discovered=1,
                offers_created=1 if promoted and not result.replayed and existing is None else 0,
                offers_updated=1 if promoted and not result.replayed and existing is not None else 0,
                offers_rejected=0 if promoted else 1,
                error=result.reason,
            )
            finish_ingestion_run(
                session,
                run_id=run_id,
                status="completed" if promoted else "partial",
            )
        return {
            "status": result.status,
            "run_id": str(run_id),
            "ingestion_raw_id": str(result.ingestion_raw_id),
            "offer_id": str(result.offer_id) if result.offer_id else None,
            "product_variant_id": str(result.product_variant_id) if result.product_variant_id else None,
            "reason": result.reason,
        }
    except Exception as exc:
        with _sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            if extraction_run_id is not None:
                extraction = session.get(ExtractionRun, extraction_run_id)
                if extraction is not None and extraction.status == "running":
                    finish_extraction_run(
                        session, run_id=extraction_run_id, status="failed",
                        error_code=type(exc).__name__,
                        error_detail=str(exc),
                    )
            record_ingestion_progress(
                session, run_id=run_id,
                offers_rejected=1, error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="failed")
        raise



def handle_notino_refresh(payload: Mapping[str, Any], *, job_id: str | None = None, attempt_number: int | None = None) -> dict[str, Any]:
    """Refresh one existing Notino offer without changing its canonical identity."""
    store_id = _store_id(payload)
    external_id = str(payload.get("external_product_id") or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")

    with _sessions()() as session, session.begin():
        store = _active_notino_store(session, store_id)
        offer = session.scalar(select(Offer).where(
            Offer.store_id == store.id,
            Offer.external_product_id == external_id,
            Offer.status == "active",
        ).limit(1))
        if offer is None:
            raise ValueError("active Notino offer not found for refresh")
        offer_id = offer.id
        run_id = start_ingestion_run(session, store_id=store.id, job_id=job_id, attempt_number=(attempt_number if attempt_number is not None else 1) if job_id is not None else None)

    try:
        observation = asyncio.run(extract_price_stock_observation(_connector(), external_id))
        with _sessions()() as session, session.begin():
            record_connector_success(session, store_id=store_id)
        if not isinstance(observation, Mapping):
            raise ValueError("Notino refresh returned no structured observation")
        parsed = _connector().parse_raw(observation)
        validation = _connector().validate_offer(parsed)
        if not validation.valid or parsed.get("currency_explicit") is not True:
            errors = validation.errors or ("currency_not_explicit",)
            raise ValueError("Notino refresh rejected: " + ";".join(errors))
        with _sessions()() as session, session.begin():
            _active_notino_store(session, store_id)
            refreshed_id = refresh_offer_observation(
                session, offer_id=offer_id, observation={
                    "price": parsed.get("price"),
                    "currency": parsed.get("currency"),
                    "availability": parsed.get("availability"),
                    "product_url": parsed.get("product_url"),
                    "url": parsed.get("url"),
                    "captured_at": observation.get("captured_at"),
                    "source_updated_at": observation.get("source_updated_at"),
                    "raw_xml": observation.get("raw_xml"),
                }, source=str(parsed.get("source") or "notino_authorized_cj_viv_xml_feed"),
                currency_explicit=parsed.get("currency_explicit") is True,
                job_id=job_id,
            )
            record_ingestion_progress(session, run_id=run_id, offers_updated=1)
            finish_ingestion_run(session, run_id=run_id, status="completed")
        return {"status": "refreshed", "run_id": str(run_id), "offer_id": str(refreshed_id)}
    except Exception as exc:
        with _sessions()() as session, session.begin():
            if isinstance(exc, ConnectorUnavailable):
                record_connector_failure(session, store_id=store_id, error=str(exc))
            record_ingestion_progress(
                session, run_id=run_id, offers_rejected=1,
                error=f"{type(exc).__name__}:{exc}",
            )
            finish_ingestion_run(session, run_id=run_id, status="partial")
        raise


def _handler_kwargs(job_id: str | None, attempt_number: int | None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if job_id is not None:
        kwargs["job_id"] = job_id
    if attempt_number is not None:
        kwargs["attempt_number"] = attempt_number
    return kwargs


def register_notino_handlers() -> None:
    """Register the validated Notino discovery, fetch and refresh stages."""
    register_handler("discover", lambda payload, *, job_id=None, attempt_number=None: handle_notino_discovery(payload, **_handler_kwargs(job_id, attempt_number)))
    register_handler("fetch", lambda payload, *, job_id=None, attempt_number=None: handle_notino_fetch(payload, **_handler_kwargs(job_id, attempt_number)))
    register_handler("refresh", lambda payload, *, job_id=None, attempt_number=None: handle_notino_refresh(payload, **_handler_kwargs(job_id, attempt_number)))
