"""SQLAlchemy persistence gate with explicit legacy-ID to UUID resolution."""
from __future__ import annotations

import re
import hashlib
import json
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Fragrance, IngestionRaw, LegacyProductIdMap, LegacyVariantIdMap,
    MatchAudit, Offer, PriceHistory, ProductVariant, Store, StoreProduct,
)

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ALLOWED_AVAILABILITY = {"in_stock", "out_of_stock"}


def _append_price_history(
    session: Session, *, offer_id: UUID, price: Decimal, currency: str,
    availability: str | None, captured_at: datetime, job_id: str | None,
) -> None:
    """Append every distinct observation; suppress only a replay of the same job/offer."""
    idempotency_key = f"{job_id}:offer:{offer_id}" if job_id else None
    values = {
        "offer_id": offer_id, "price": price, "currency": currency,
        "availability": availability, "captured_at": captured_at,
        "idempotency_key": idempotency_key,
    }
    if idempotency_key is None:
        session.add(PriceHistory(**values))
        return
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None
    if dialect_insert is not None:
        session.execute(
            dialect_insert(PriceHistory).values(**values).on_conflict_do_nothing(
                index_elements=["idempotency_key"]
            )
        )
        return
    existing = session.scalar(select(PriceHistory.id).where(
        PriceHistory.idempotency_key == idempotency_key
    ).limit(1))
    if existing is None:
        session.add(PriceHistory(**values))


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


def ensure_store_product_identity(
    session: Session, *, store_id: UUID, external_product_id: str | None,
    raw_payload: dict,
) -> StoreProduct | None:
    """Get or create the stable retailer identity without inventing an ID."""
    external_id = str(external_product_id or "").strip()
    if not external_id:
        return None

    product_url = raw_payload.get("product_url")
    canonical_url = (
        product_url.strip()
        if isinstance(product_url, str) and product_url.strip()
        else None
    )
    raw_title = next((
        value.strip() for key in ("title", "name", "raw_name")
        if isinstance((value := raw_payload.get(key)), str) and value.strip()
    ), None)

    values = {
        "id": uuid4(),
        "store_id": store_id,
        "external_product_id": external_id,
        "canonical_url": canonical_url,
        "raw_title": raw_title,
        "status": "discovered",
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None

    if dialect_insert is not None:
        statement = dialect_insert(StoreProduct).values(**values).on_conflict_do_nothing(
            index_elements=["store_id", "external_product_id"]
        )
        session.execute(statement)

    product = session.scalar(select(StoreProduct).where(
        StoreProduct.store_id == store_id,
        StoreProduct.external_product_id == external_id,
    ).limit(1))
    if product is None:
        product = StoreProduct(**values)
        session.add(product)
        session.flush()
    else:
        from datetime import datetime, timezone
        product.last_seen_at = datetime.now(timezone.utc)
        product.updated_at = product.last_seen_at
        if not product.canonical_url and canonical_url:
            product.canonical_url = canonical_url
        if not product.raw_title and raw_title:
            product.raw_title = raw_title
        session.flush()
    return product


def stage_raw_offer(
    session: Session, *, store_id: UUID, raw_payload: dict,
    external_product_id: str | None = None, job_id: str | None = None,
) -> UUID:
    """Persist one retailer event; the same job/event reuses its original row."""
    if not isinstance(raw_payload, dict):
        raise TypeError("raw_payload must be a dict")
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")
    normalized_external_id = (
        str(external_product_id).strip() if external_product_id is not None else ""
    ) or None
    idempotency_key = None
    if job_id:
        identity = normalized_external_id or hashlib.sha256(
            json.dumps(raw_payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
        idempotency_key = f"{job_id}:ingestion_raw:{store_id}:{identity}"
        existing_id = session.scalar(select(IngestionRaw.id).where(
            IngestionRaw.idempotency_key == idempotency_key
        ).limit(1))
        if existing_id is not None:
            return existing_id

    store_product = ensure_store_product_identity(
        session, store_id=store_id,
        external_product_id=normalized_external_id, raw_payload=raw_payload,
    )
    values = {
        "id": uuid4(),
        "store_id": store_id,
        "raw_payload": raw_payload,
        "idempotency_key": idempotency_key,
        "external_product_id": normalized_external_id,
        "store_product_id": store_product.id if store_product else None,
        "status": "pending",
    }
    if idempotency_key is not None:
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as dialect_insert
        else:
            dialect_insert = None
        if dialect_insert is not None:
            session.execute(
                dialect_insert(IngestionRaw).values(**values).on_conflict_do_nothing(
                    index_elements=["idempotency_key"]
                )
            )
            event_id = session.scalar(select(IngestionRaw.id).where(
                IngestionRaw.idempotency_key == idempotency_key
            ).limit(1))
            if event_id is None:
                raise RuntimeError("ingestion event conflict could not be resolved")
            return event_id
    row = IngestionRaw(**values)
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
    if row.status == "matched":
        same_decision = (
            row.product_variant_id == product_variant_id
            and row.match_method == method
            and row.match_confidence == confidence
            and row.rejection_reason == (reason if product_variant_id is None else None)
        )
        if same_decision:
            return row.status
        raise ValueError("replayed ingestion event produced a conflicting match decision")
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
                  confidence: Decimal | None = None, job_id: str | None = None) -> UUID:
    """Idempotently create/update one store offer and append price history."""
    row = session.get(IngestionRaw, ingestion_raw_id)
    if row is None:
        raise ValueError("unknown ingestion_raw_id")
    if row.status == "promoted":
        if job_id and row.idempotency_key and row.idempotency_key.startswith(f"{job_id}:ingestion_raw:"):
            prior_offer_query = select(Offer.id).where(
                Offer.store_id == row.store_id
            )
            if row.external_product_id:
                prior_offer_query = prior_offer_query.where(
                    Offer.external_product_id == row.external_product_id
                )
            else:
                prior_offer_query = prior_offer_query.where(
                    Offer.product_variant_id == row.product_variant_id,
                    Offer.external_product_id.is_(None),
                )
            prior_offer_id = session.scalar(
                prior_offer_query.order_by(Offer.captured_at.desc()).limit(1)
            )
            if prior_offer_id is not None:
                return prior_offer_id
        raise PromotionRejected("ingestion row was already promoted by another execution")
    if row.status != "matched" or row.product_variant_id is None:
        raise PromotionRejected("only rows with a resolved UUID match can be promoted")
    store = session.get(Store, row.store_id)
    if store is None or store.status != "active":
        raise PromotionRejected("store is not active")
    if session.get(ProductVariant, row.product_variant_id) is None:
        raise PromotionRejected("canonical product variant UUID does not exist")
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

    store_product = (
        session.get(StoreProduct, row.store_product_id)
        if row.store_product_id is not None else None
    )
    if row.store_product_id is not None and (
        store_product is None or store_product.store_id != row.store_id
    ):
        raise PromotionRejected("retailer product identity does not belong to ingestion store")
    if store_product is not None:
        if (
            store_product.product_variant_id is not None
            and store_product.product_variant_id != row.product_variant_id
        ):
            raise PromotionRejected("retailer product is linked to a different canonical variant")
        store_product.product_variant_id = row.product_variant_id
        store_product.status = "active"
        observed_at = datetime.now(timezone.utc)
        store_product.last_seen_at = observed_at
        store_product.updated_at = observed_at

    existing = None
    if row.external_product_id:
        existing = session.scalar(select(Offer).where(
            Offer.store_id == row.store_id,
            Offer.external_product_id == row.external_product_id,
        ).order_by(Offer.captured_at.desc()).limit(1))
    elif row.external_product_id is None:
        # Compatibility fallback only for legacy observations without a retailer ID.
        existing = session.scalar(select(Offer).where(
            Offer.store_id == row.store_id,
            Offer.product_variant_id == row.product_variant_id,
            Offer.external_product_id.is_(None),
        ).order_by(Offer.captured_at.desc()).limit(1))
    if existing is not None and existing.product_variant_id != row.product_variant_id:
        raise PromotionRejected(
            "external product identity is already linked to a different canonical variant"
        )
    if (
        existing is not None and existing.store_product_id is not None
        and row.store_product_id is not None
        and existing.store_product_id != row.store_product_id
    ):
        raise PromotionRejected("offer is linked to a different retailer product identity")

    if existing is None:
        offer = Offer(
            ingestion_raw_id=row.id, store_product_id=row.store_product_id,
            store_id=row.store_id, product_variant_id=row.product_variant_id,
            external_product_id=row.external_product_id, url=url, price=price,
            currency=currency, availability=availability, source=source,
            confidence=confidence if confidence is not None else row.match_confidence,
            captured_at=captured_at,
            status="active",
        )
        session.add(offer)
        session.flush()
        _append_price_history(
            session, offer_id=offer.id, price=price, currency=currency,
            availability=availability, captured_at=captured_at, job_id=job_id,
        )
        offer_id = offer.id
    else:
        existing.ingestion_raw_id = row.id
        existing.store_product_id = row.store_product_id or existing.store_product_id
        existing.external_product_id = row.external_product_id or existing.external_product_id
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
        _append_price_history(
            session, offer_id=existing.id, price=price, currency=currency,
            availability=availability, captured_at=captured_at, job_id=job_id,
        )
        offer_id = existing.id
        session.flush()

    audit_values = {
        "ingestion_raw_id": row.id,
        "offer_id": offer_id,
        "product_variant_id": row.product_variant_id,
        "method": row.match_method or "unspecified",
        "confidence": confidence if confidence is not None else row.match_confidence,
        "reason": "promoted_from_resolved_canonical_variant_match",
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None
    if dialect_insert is not None:
        session.execute(
            dialect_insert(MatchAudit).values(**audit_values).on_conflict_do_nothing(
                index_elements=["ingestion_raw_id"]
            )
        )
    elif session.scalar(select(MatchAudit.id).where(
        MatchAudit.ingestion_raw_id == row.id
    ).limit(1)) is None:
        session.add(MatchAudit(**audit_values))
    row.status = "promoted"
    session.flush()
    return offer_id
