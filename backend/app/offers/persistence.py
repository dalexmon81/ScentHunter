"""SQLAlchemy persistence gate with explicit legacy-ID to UUID resolution."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.catalog.normalization import normalize_retailer_product_id

from app.models import (
    Fragrance, IngestionRaw, LegacyProductIdMap, LegacyVariantIdMap,
    MatchAudit, Offer, PriceHistory, ProductVariant, Store, StoreProduct,
)

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ALLOWED_AVAILABILITY = {"in_stock", "out_of_stock"}


class PromotionRejected(ValueError):
    """A staged retailer row failed the publication contract."""


@dataclass(frozen=True)
class ResolvedLegacyIds:
    fragrance_id: UUID
    product_variant_id: UUID


def resolve_legacy_ids(
    session: Session, *, legacy_product_id: str | None,
    legacy_variant_id: str | None,
) -> ResolvedLegacyIds | None:
    """Resolve only explicit persisted mappings; never synthesize UUIDs."""
    if not legacy_product_id or not legacy_variant_id:
        return None
    product_map = session.get(LegacyProductIdMap, legacy_product_id)
    variant_map = session.get(LegacyVariantIdMap, legacy_variant_id)
    if product_map is None or variant_map is None:
        return None
    fragrance = session.get(Fragrance, product_map.fragrance_id)
    variant = session.get(ProductVariant, variant_map.product_variant_id)
    if fragrance is None or variant is None or variant.fragrance_id != fragrance.id:
        return None
    return ResolvedLegacyIds(
        fragrance_id=fragrance.id,
        product_variant_id=variant.id,
    )



def _get_or_create_store_product(
    session: Session, *, store_id: UUID, external_id: str,
    raw_payload: dict,
) -> StoreProduct:
    """Resolve one retailer identity safely when workers race to create it."""
    product = session.scalar(select(StoreProduct).where(
        StoreProduct.store_id == store_id,
        StoreProduct.external_product_id == external_id,
    ))
    if product is None:
        candidate = StoreProduct(
            store_id=store_id,
            external_product_id=external_id,
            canonical_url=raw_payload.get("product_url") or raw_payload.get("url"),
            raw_title=(
                raw_payload.get("title")
                or raw_payload.get("raw_name")
                or raw_payload.get("name")
            ),
            status="discovered",
        )
        try:
            # The savepoint lets us recover from the unique-key race without
            # rolling back the caller's entire ingestion transaction.
            with session.begin_nested():
                session.add(candidate)
                session.flush()
            product = candidate
        except IntegrityError:
            product = session.scalar(select(StoreProduct).where(
                StoreProduct.store_id == store_id,
                StoreProduct.external_product_id == external_id,
            ))
            if product is None:
                raise
    product.last_seen_at = datetime.now(timezone.utc)
    product.canonical_url = (
        raw_payload.get("product_url")
        or raw_payload.get("url")
        or product.canonical_url
    )
    product.raw_title = (
        raw_payload.get("title")
        or raw_payload.get("raw_name")
        or raw_payload.get("name")
        or product.raw_title
    )
    return product


def stage_raw_offer(session: Session, *, store_id: UUID, raw_payload: dict,
                    external_product_id: str | None = None) -> UUID:
    """Persist original retailer payload as pending. Caller owns transaction."""
    if not isinstance(raw_payload, dict):
        raise TypeError("raw_payload must be a dict")
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")
    external_id = normalize_retailer_product_id(external_product_id)
    if not external_id:
        external_id = None
    store_product = (
        _get_or_create_store_product(
            session, store_id=store_id, external_id=external_id,
            raw_payload=raw_payload,
        )
        if external_id else None
    )

    row = IngestionRaw(
        store_id=store_id,
        raw_payload=raw_payload,
        external_product_id=external_id,
        store_product_id=store_product.id if store_product is not None else None,
        status="pending",
    )
    session.add(row)
    session.flush()
    return row.id


def record_match(session: Session, *, ingestion_raw_id: UUID,
                 product_variant_id: UUID | None, method: str,
                 confidence: Decimal | None = None, reason: str | None = None,
                 unresolved_status: str = "unmatched") -> str:
    """Persist UUID match; unresolved rows never receive a variant UUID."""
    row = session.get(IngestionRaw, ingestion_raw_id)
    if row is None:
        raise ValueError("unknown ingestion_raw_id")
    if row.status not in {"pending", "unmatched"}:
        raise ValueError(f"cannot match row in status {row.status}")
    if not method or not method.strip():
        raise ValueError("match method is required")
    if confidence is not None and (not confidence.is_finite() or not 0 <= confidence <= 1):
        raise ValueError("confidence must be between 0 and 1")
    if product_variant_id is None:
        if unresolved_status not in {"pending", "unmatched"}:
            raise ValueError("unresolved_status must be pending or unmatched")
        row.status = unresolved_status
        row.product_variant_id = None
        row.match_method = method
        row.match_confidence = confidence
        row.rejection_reason = reason or "no_canonical_variant_match"
    else:
        variant = session.get(ProductVariant, product_variant_id)
        if variant is None:
            raise ValueError("canonical product variant UUID does not exist")
        row.status = "matched"
        row.product_variant_id = variant.id
        row.match_method = method
        row.match_confidence = confidence
        row.rejection_reason = None
        if row.store_product_id is not None:
            store_product = session.get(StoreProduct, row.store_product_id)
            if store_product is None or store_product.store_id != row.store_id:
                raise ValueError("store product identity does not belong to ingestion store")
            if (
                store_product.product_variant_id is not None
                and store_product.product_variant_id != variant.id
            ):
                raise ValueError("retailer product is already linked to a different canonical variant")
            store_product.product_variant_id = variant.id
    session.flush()
    return row.status


def record_legacy_match(
    session: Session, *, ingestion_raw_id: UUID,
    legacy_product_id: str, legacy_variant_id: str,
    method: str, confidence: Decimal | None = None,
    unresolved_status: str = "unmatched",
) -> ResolvedLegacyIds | None:
    """Persist historical matcher IDs, resolve via DB maps, then assign UUID."""
    row = session.get(IngestionRaw, ingestion_raw_id)
    if row is None:
        raise ValueError("unknown ingestion_raw_id")
    if row.status not in {"pending", "unmatched"}:
        raise ValueError(f"cannot resolve row in status {row.status}")
    row.legacy_product_id = legacy_product_id
    row.legacy_variant_id = legacy_variant_id
    resolved = resolve_legacy_ids(
        session, legacy_product_id=legacy_product_id,
        legacy_variant_id=legacy_variant_id,
    )
    if resolved is None:
        record_match(
            session, ingestion_raw_id=ingestion_raw_id,
            product_variant_id=None, method=method, confidence=confidence,
            reason="legacy_catalog_id_mapping_not_found_or_inconsistent",
            unresolved_status=unresolved_status,
        )
        return None
    record_match(
        session, ingestion_raw_id=ingestion_raw_id,
        product_variant_id=resolved.product_variant_id,
        method=method, confidence=confidence,
    )
    return resolved


def promote_offer(session: Session, *, ingestion_raw_id: UUID, price: Decimal,
                  currency: str, url: str, availability: str, source: str,
                  confidence: Decimal | None = None) -> UUID:
    """Idempotently create/update one store offer and append price history."""
    row = session.get(IngestionRaw, ingestion_raw_id)
    if row is None:
        raise ValueError("unknown ingestion_raw_id")
    if row.status != "matched" or row.product_variant_id is None:
        raise PromotionRejected("only rows with a resolved UUID match can be promoted")
    store = session.get(Store, row.store_id)
    if store is None or store.status != "active":
        raise PromotionRejected("store is not active")
    variant = session.get(ProductVariant, row.product_variant_id)
    if variant is None:
        raise PromotionRejected("canonical product variant UUID does not exist")

    external_id = normalize_retailer_product_id(row.external_product_id)
    if not external_id:
        external_id = None
    row.external_product_id = external_id
    store_product = (
        _get_or_create_store_product(
            session, store_id=row.store_id, external_id=external_id,
            raw_payload=row.raw_payload,
        )
        if external_id else None
    )
    if store_product is not None:
        if (
            store_product.product_variant_id is not None
            and store_product.product_variant_id != variant.id
        ):
            raise PromotionRejected(
                "retailer product identity is already linked to a different canonical variant"
            )
        store_product.product_variant_id = variant.id
        store_product.status = "active"
        store_product.last_seen_at = datetime.now(timezone.utc)
        row.store_product_id = store_product.id
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise PromotionRejected("price must be a positive finite Decimal")
    if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        raise PromotionRejected("currency must be an uppercase ISO 4217 code")
    if availability not in _ALLOWED_AVAILABILITY:
        raise PromotionRejected("availability must be explicit")
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PromotionRejected("offer URL must be absolute HTTP(S)")
    if not source or not source.strip():
        raise PromotionRejected("source is required")
    if confidence is not None and (not confidence.is_finite() or not 0 <= confidence <= 1):
        raise PromotionRejected("confidence must be between 0 and 1")

    captured_at = datetime.now(timezone.utc)
    direct_notino = (
        store.slug == "notino-fr"
        and row.raw_payload.get("source") == "notino_public_storefront"
    )
    from app.connectors.notino_provider_freshness import apish_observed_at
    apish_notino = store.slug == "notino-fr" and apish_observed_at(row.raw_payload) is not None
    if apish_notino:
        captured_at = apish_observed_at(row.raw_payload)
    elif direct_notino:
        observed_at = row.raw_payload.get("captured_at")
        if not observed_at:
            raise PromotionRejected("notino_direct_missing_captured_at")
        try:
            parsed_capture_time = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
        except ValueError:
            raise PromotionRejected("notino_direct_captured_at_invalid") from None
        if parsed_capture_time.tzinfo is None:
            raise PromotionRejected("notino_direct_captured_at_missing_timezone")
        captured_at = parsed_capture_time.astimezone(timezone.utc)
        if captured_at > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise PromotionRejected("notino_direct_captured_at_in_future")
    else:
        source_updated_at = row.raw_payload.get("source_updated_at")
        if source_updated_at:
            try:
                parsed_source_time = datetime.fromisoformat(str(source_updated_at).replace("Z", "+00:00"))
            except ValueError:
                raise PromotionRejected("retailer_source_updated_at_invalid") from None
            if parsed_source_time.tzinfo is None:
                raise PromotionRejected("retailer_source_updated_at_missing_timezone")
            captured_at = parsed_source_time.astimezone(timezone.utc)
            if captured_at > datetime.now(timezone.utc) + timedelta(minutes=5):
                raise PromotionRejected("retailer_source_updated_at_in_future")
        elif store.slug == "notino-fr":
            raise PromotionRejected("missing_retailer_source_updated_at")

    existing = None
    if external_id:
        # A retailer-local identity is authoritative. Never collapse two
        # distinct SKUs merely because they resolve to the same canonical variant.
        existing = session.scalar(select(Offer).where(
            Offer.store_id == row.store_id,
            Offer.external_product_id == external_id,
        ).order_by(Offer.captured_at.desc()).limit(1))
    else:
        # Compatibility fallback only for legacy observations without a
        # retailer-local identifier.
        existing = session.scalar(select(Offer).where(
            Offer.store_id == row.store_id,
            Offer.product_variant_id == row.product_variant_id,
            Offer.external_product_id.is_(None),
        ).order_by(Offer.captured_at.desc()).limit(1))
    if existing is not None and existing.product_variant_id != row.product_variant_id:
        raise PromotionRejected(
            "external product identity is already linked to a different canonical variant"
        )

    if existing is None:
        offer = Offer(
            ingestion_raw_id=row.id, store_id=row.store_id,
            store_product_id=store_product.id if store_product is not None else None,
            product_variant_id=row.product_variant_id,
            external_product_id=external_id, url=url, price=price,
            currency=currency, availability=availability, source=source,
            confidence=confidence if confidence is not None else row.match_confidence,
            captured_at=captured_at,
            status="active",
        )
        session.add(offer)
        session.flush()
        session.add(PriceHistory(offer_id=offer.id, price=price,
                                 currency=currency, availability=availability,
                                 captured_at=captured_at))
        offer_id = offer.id
    else:
        existing.ingestion_raw_id = row.id
        existing.store_product_id = store_product.id if store_product is not None else existing.store_product_id
        existing.external_product_id = external_id or existing.external_product_id
        existing.product_variant_id = row.product_variant_id
        existing.url = url
        existing.captured_at = captured_at
        existing.price = price
        existing.currency = currency
        existing.availability = availability
        existing.source = source
        existing.confidence = confidence if confidence is not None else row.match_confidence
        existing.valid_until = None
        existing.status = "active"
        # Keep one current Offer row per store/product, but preserve every
        # successful refresh observation in price history. Identical prices at
        # different capture times are still useful evidence of price stability.
        session.add(PriceHistory(
            offer_id=existing.id, price=price,
            currency=currency, availability=availability,
            captured_at=captured_at,
        ))
        offer_id = existing.id
        session.flush()

    session.add(MatchAudit(
        offer_id=offer_id, product_variant_id=row.product_variant_id,
        method=row.match_method or "unspecified",
        confidence=confidence if confidence is not None else row.match_confidence,
        reason="promoted_from_resolved_canonical_variant_match",
    ))
    row.status = "promoted"
    session.flush()
    return offer_id
