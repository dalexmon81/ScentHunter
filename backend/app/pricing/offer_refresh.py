"""Persist a verified refresh observation without changing canonical identity."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import IngestionRaw, Offer, Store, StoreProduct
from app.offers.persistence import _append_price_history, ensure_store_product_identity, stage_raw_offer


def refresh_offer_observation(
    session: Session, *, offer_id: UUID, observation: dict,
    source: str, currency_explicit: bool, job_id: str | None = None,
) -> UUID:
    """Update one existing offer and append price history after strict validation.

    The caller owns the transaction. Refresh never changes the canonical variant.
    """
    offer = session.get(Offer, offer_id)
    if offer is None:
        raise ValueError("unknown offer_id")
    store = session.get(Store, offer.store_id)
    if store is None or store.status != "active":
        raise ValueError("offer store is not active")
    if not isinstance(observation, dict):
        raise TypeError("observation must be a dict")

    price = Decimal(str(observation.get("price")))
    if not price.is_finite() or price <= 0:
        raise ValueError("refresh price must be positive and finite")
    currency = observation.get("currency")
    if not isinstance(currency, str) or len(currency) != 3 or currency != currency.upper():
        raise ValueError("refresh currency must be an uppercase ISO code")
    availability = observation.get("availability")
    if availability not in {"in_stock", "out_of_stock"}:
        raise ValueError("refresh availability must be explicit")
    url = str(observation.get("product_url") or observation.get("url") or offer.url).strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("refresh URL must be absolute HTTP(S)")
    if currency != offer.currency:
        raise ValueError("refresh currency changed; manual review required")
    if currency_explicit is not True:
        raise ValueError("refresh currency must be explicit in retailer source")

    source_updated_at = observation.get("source_updated_at")
    if store.slug == "notino-fr" and not source_updated_at:
        raise ValueError("Notino refresh missing retailer source_updated_at")
    captured_at = datetime.now(timezone.utc)
    if source_updated_at:
        try:
            parsed_source_time = datetime.fromisoformat(str(source_updated_at).replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("retailer source_updated_at is invalid") from None
        if parsed_source_time.tzinfo is None:
            raise ValueError("retailer source_updated_at must include a timezone")
        captured_at = parsed_source_time.astimezone(timezone.utc)
        if captured_at > datetime.now(timezone.utc):
            raise ValueError("retailer source_updated_at cannot be in the future")
    raw_payload = {
        "refresh_observation": observation, "source": source,
        "source_updated_at": source_updated_at, "currency_explicit": True,
    }
    store_product = (
        session.get(StoreProduct, offer.store_product_id)
        if offer.store_product_id is not None else None
    )
    if offer.store_product_id is not None and (
        store_product is None or store_product.store_id != offer.store_id
    ):
        raise ValueError("retailer product identity does not belong to offer store")
    if store_product is None and offer.external_product_id:
        store_product = ensure_store_product_identity(
            session, store_id=offer.store_id,
            external_product_id=offer.external_product_id,
            raw_payload={
                "product_url": observation.get("product_url"),
                "title": observation.get("title"),
            },
        )
    if store_product is not None:
        observed_at = datetime.now(timezone.utc)
        store_product.last_seen_at = observed_at
        store_product.updated_at = observed_at
        store_product.status = "active"
        if store_product.product_variant_id is None:
            store_product.product_variant_id = offer.product_variant_id
        elif store_product.product_variant_id != offer.product_variant_id:
            raise ValueError("retailer product is linked to a different canonical variant")

    raw_id = stage_raw_offer(
        session, store_id=offer.store_id, raw_payload=raw_payload,
        external_product_id=offer.external_product_id, job_id=job_id,
    )
    raw = session.get(IngestionRaw, raw_id)
    if raw is None:
        raise RuntimeError("refresh ingestion event could not be loaded")
    if (
        job_id and raw.status == "promoted" and raw.idempotency_key
        and raw.idempotency_key.startswith(f"{job_id}:ingestion_raw:")
    ):
        # A late retry must not roll the current Offer back to an older snapshot.
        return offer.id
    raw.store_product_id = store_product.id if store_product else None
    raw.status = "promoted"
    raw.product_variant_id = offer.product_variant_id
    raw.match_method = "existing_offer_identity_refresh"
    raw.match_confidence = offer.confidence
    session.flush()

    offer.ingestion_raw_id = raw.id
    offer.store_product_id = store_product.id if store_product else offer.store_product_id
    offer.url = url
    offer.price = price
    offer.currency = currency
    offer.availability = availability
    offer.source = source
    offer.captured_at = captured_at
    offer.valid_until = None
    offer.status = "active"
    _append_price_history(
        session, offer_id=offer.id, price=price, currency=currency,
        availability=availability, captured_at=captured_at, job_id=job_id,
    )
    session.flush()
    return offer.id
