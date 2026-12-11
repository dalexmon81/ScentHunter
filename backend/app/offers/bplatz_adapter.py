"""Bplatz adapter using canonical-first matching and shared offer persistence."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy.orm import Session

from app.catalog.normalization import normalize_retailer_product_id
from app.matching.canonical_matching import resolve_canonical_variant
from app.matching.gtin_evidence import record_gtin_observation
from app.matching.legacy_fallback import LegacyOfferMatcher, resolve_legacy_catalog_match
from app.models import ProductVariant, Store
from app.offers.normalization import normalize_offer
from app.offers.persistence import (
    promote_offer, record_legacy_match, record_match, stage_raw_offer,
)



def _bplatz_external_product_id(raw_record: dict) -> str | None:
    """Return a stable retailer-local ID that fits the catalog's 240-char column."""
    value = (
        raw_record.get("external_product_id")
        or raw_record.get("retailer_product_id")
        or raw_record.get("sku")
        or raw_record.get("product_id")
        or raw_record.get("productId")
        or raw_record.get("id")
    )
    normalized = normalize_retailer_product_id(value)
    if normalized and len(normalized) <= 240:
        return normalized

    # A product URL is a safe fallback only when no retailer ID exists.
    url_value = raw_record.get("product_url") or raw_record.get("url")
    url = normalize_retailer_product_id(url_value)
    if not url:
        return None
    if len(url) <= 240:
        return url
    if not _is_valid_bplatz_product_url(url):
        return None
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return "bplatz:url:sha256:" + digest


def _is_valid_bplatz_product_url(value: str | None) -> bool:
    try:
        parsed = urlparse(str(value or ""))
        host = (parsed.hostname or "").lower().rstrip(".")
        return (
            parsed.scheme == "https"
            and host in {"bplatz.de", "www.bplatz.de", "en.bplatz.de"}
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and parsed.path.lower().startswith("/products/")
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class BplatzPhase2Result:
    ingestion_raw_id: UUID
    status: str
    offer_id: UUID | None = None
    fragrance_id: UUID | None = None
    product_variant_id: UUID | None = None
    reason: str | None = None


def persist_bplatz_record(
    session: Session, *, store_id: UUID, raw_record: dict,
    matcher: LegacyOfferMatcher, currency_default: str = "EUR",
) -> BplatzPhase2Result:
    """Stage one Bplatz record, match canonically first, then use strict legacy fallback.

    No network calls, commits, schema changes, or guessed identity mappings occur
    here. Ambiguous canonical matches remain pending and never fall through.
    """
    if not isinstance(raw_record, dict):
        raise TypeError("raw_record must be a dict")

    external_id = _bplatz_external_product_id(raw_record)

    try:
        normalized = normalize_offer(
            raw_record, retailer="Bplatz", currency_default=currency_default,
        )
    except (TypeError, ValueError) as exc:
        raw_id = stage_raw_offer(
            session, store_id=store_id, raw_payload=raw_record,
            external_product_id=external_id,
        )
        reason = f"normalization_failed:{type(exc).__name__}:{exc}"
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method="bplatz_normalizer", reason=reason, unresolved_status="pending",
        )
        return BplatzPhase2Result(raw_id, "pending", reason=reason)

    raw_id = stage_raw_offer(
        session, store_id=store_id, raw_payload=raw_record,
        external_product_id=external_id,
    )

    canonical_record = dict(raw_record)
    canonical_record.setdefault("title", normalized.raw_name)
    canonical_record.setdefault("raw_name", normalized.raw_name)
    if normalized.brand_raw:
        canonical_record.setdefault("brand_raw", normalized.brand_raw)
    if normalized.size_ml is not None:
        canonical_record.setdefault("size_ml", normalized.size_ml)

    canonical = resolve_canonical_variant(
        session, store_id=store_id,
        external_product_id=external_id,
        record=canonical_record,
    )

    resolved_variant_id: UUID | None = None
    resolved_fragrance_id: UUID | None = None
    confidence: Decimal | None = None

    if canonical.match is not None:
        resolved_variant_id = canonical.match.product_variant_id
        confidence = canonical.match.confidence
        record_match(
            session, ingestion_raw_id=raw_id,
            product_variant_id=resolved_variant_id,
            method=canonical.match.method,
            confidence=confidence, reason=canonical.match.reason,
        )
        # CanonicalMatch carries only the variant; the result contract also
        # reports its fragrance, as the legacy-fallback branch below does.
        variant = session.get(ProductVariant, resolved_variant_id)
        if variant is not None:
            resolved_fragrance_id = variant.fragrance_id
        store = session.get(Store, store_id)
        if normalized.gtin_validation_reason == "valid_gs1_gtin":
            record_gtin_observation(
                session, product_variant_id=resolved_variant_id,
                value=normalized.gtin_raw, source="bplatz",
                market=store.country if store is not None else None,
                retailer_product_id=external_id,
            )
    elif canonical.reason != "no_canonical_variant_match":
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method="bplatz_canonical_matcher", reason=canonical.reason,
            unresolved_status="pending",
        )
        return BplatzPhase2Result(raw_id, "pending", reason=canonical.reason)
    else:
        legacy_match = resolve_legacy_catalog_match(matcher, normalized)
        if legacy_match.reason:
            record_match(
                session, ingestion_raw_id=raw_id, product_variant_id=None,
                method="bplatz_legacy_fallback", reason=legacy_match.reason,
                unresolved_status="pending",
            )
            return BplatzPhase2Result(raw_id, "pending", reason=legacy_match.reason)
        resolved = record_legacy_match(
            session, ingestion_raw_id=raw_id,
            legacy_product_id=legacy_match.legacy_product_id,
            legacy_variant_id=legacy_match.legacy_variant_id,
            method="bplatz_legacy_fallback", unresolved_status="pending",
        )
        if resolved is None:
            return BplatzPhase2Result(
                raw_id, "pending",
                reason="legacy_catalog_id_mapping_not_found_or_inconsistent",
            )
        resolved_variant_id = resolved.product_variant_id
        resolved_fragrance_id = resolved.fragrance_id
        store = session.get(Store, store_id)
        if normalized.gtin_validation_reason == "valid_gs1_gtin":
            record_gtin_observation(
                session, product_variant_id=resolved_variant_id,
                value=normalized.gtin_raw, source="bplatz",
                market=store.country if store is not None else None,
                retailer_product_id=external_id,
            )

    currency_explicit = bool(raw_record.get("currency_explicit")) or any(
        isinstance(raw_record.get(field), str) and raw_record[field].strip()
        for field in ("currency", "currency_code", "currencyCode")
    )
    if not currency_explicit:
        return BplatzPhase2Result(
            raw_id, "matched", fragrance_id=resolved_fragrance_id,
            product_variant_id=resolved_variant_id,
            reason="currency_not_explicit_in_source",
        )

    if (
        not isinstance(normalized.price, Decimal)
        or not normalized.price.is_finite()
        or normalized.price <= 0
    ):
        return BplatzPhase2Result(
            raw_id, "matched", fragrance_id=resolved_fragrance_id,
            product_variant_id=resolved_variant_id, reason="missing_or_invalid_price",
        )
    parsed_url = urlparse(normalized.product_url or "")
    if not _is_valid_bplatz_product_url(normalized.product_url):
        return BplatzPhase2Result(
            raw_id, "matched", fragrance_id=resolved_fragrance_id,
            product_variant_id=resolved_variant_id, reason="url_outside_approved_bplatz_hosts",
        )
    if normalized.availability not in {"in_stock", "out_of_stock"}:
        return BplatzPhase2Result(
            raw_id, "matched", fragrance_id=resolved_fragrance_id,
            product_variant_id=resolved_variant_id, reason="availability_not_explicit",
        )

    offer_id = promote_offer(
        session, ingestion_raw_id=raw_id, price=normalized.price,
        currency=normalized.currency, url=normalized.product_url,
        availability=normalized.availability, source="bplatz_parser",
        confidence=confidence,
    )
    return BplatzPhase2Result(
        raw_id, "promoted", offer_id=offer_id,
        fragrance_id=resolved_fragrance_id,
        product_variant_id=resolved_variant_id,
    )
