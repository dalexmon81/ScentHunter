"""Shared persistence path for structured retailer connectors.

The connector performs retailer-specific parsing; this service stages the
original evidence, resolves only explicit legacy catalog mappings, and publishes
only offers that pass the shared validation gate. The caller owns the transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.catalog.normalization import normalize_retailer_product_id
from app.connectors.base import StoreConnector
from app.models import IngestionRaw, Store
from app.matching.canonical_matching import resolve_canonical_variant
from app.matching.gtin_evidence import record_gtin_observation
from app.offers.persistence import (
    promote_offer, record_legacy_match, record_match, stage_raw_offer,
)
from app.matching.legacy_fallback import LegacyOfferMatcher, resolve_legacy_catalog_match
from app.offers.normalization import normalize_offer


@dataclass(frozen=True)
class ConnectorIngestionResult:
    ingestion_raw_id: UUID
    status: str
    offer_id: UUID | None = None
    product_variant_id: UUID | None = None
    reason: str | None = None


def persist_connector_record(
    session: Session, *, connector: StoreConnector, store_id: UUID,
    raw_record: dict, matcher: LegacyOfferMatcher,
) -> ConnectorIngestionResult:
    """Stage, normalize, match and optionally publish one connector record.

    No network calls, commits, schema changes, or guessed identity mappings are
    performed here. Unmatched/invalid rows remain in staging for review.
    """
    if not isinstance(raw_record, dict):
        raise TypeError("raw_record must be a dict")

    external_id = normalize_retailer_product_id(
        raw_record.get("external_product_id")
        or raw_record.get("retailer_product_id")
        or raw_record.get("sku")
        or raw_record.get("product_id")
        or raw_record.get("productId")
        or raw_record.get("id")
    )
    raw_payload = dict(raw_record)
    raw_payload["currency_explicit"] = bool(raw_record.get("currency_explicit", False))
    if raw_record.get("source_updated_at"):
        raw_payload["source_updated_at"] = raw_record["source_updated_at"]
    raw_payload["connector_store_key"] = connector.store_key
    raw_id = stage_raw_offer(
        session, store_id=store_id, raw_payload=raw_payload,
        external_product_id=external_id,
    )

    source_store = session.get(Store, store_id)
    is_direct_notino = (
        connector.store_key == "notino"
        and source_store is not None
        and source_store.slug == "notino-fr"
        and raw_record.get("source") == "notino_public_storefront"
    )
    from app.connectors.notino_provider_freshness import apish_observed_at
    is_apish_notino = (
        connector.store_key == "notino"
        and source_store is not None
        and source_store.slug == "notino-fr"
        and raw_record.get("source") == "api_sh_notino"
        and apish_observed_at(raw_record) is not None
    )
    if (
        connector.store_key == "notino" and source_store is not None
        and source_store.slug == "notino-fr"
        and not is_direct_notino and not is_apish_notino
        and not raw_record.get("source_updated_at")
    ):
        reason = "missing_retailer_source_updated_at"
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method="notino_source_freshness_gate", reason=reason,
            unresolved_status="pending",
        )
        return ConnectorIngestionResult(raw_id, "pending", reason=reason)

    try:
        parsed = connector.parse_raw(raw_record)
        if not isinstance(parsed, dict):
            parsed = dict(parsed)
    except (TypeError, ValueError) as exc:
        reason = f"connector_parse_failed:{type(exc).__name__}:{exc}"
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method=f"{connector.store_key}_connector_parser",
            reason=reason, unresolved_status="pending",
        )
        return ConnectorIngestionResult(raw_id, "pending", reason=reason)

    raw_payload["currency_explicit"] = bool(
        parsed.get("currency_explicit", raw_payload["currency_explicit"])
    )
    staged = session.get(IngestionRaw, raw_id)
    staged.raw_payload = raw_payload

    try:
        normalized = normalize_offer(parsed, retailer=connector.store_key)
    except (TypeError, ValueError) as exc:
        reason = f"normalization_failed:{type(exc).__name__}:{exc}"
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method=f"{connector.store_key}_connector_normalizer",
            reason=reason, unresolved_status="pending",
        )
        return ConnectorIngestionResult(raw_id, "pending", reason=reason)

    # Prefer database-native canonical identity. The legacy matcher remains a
    # transitional fallback only when the new matcher cannot establish a safe
    # match; it is never allowed to override a successful canonical resolution.
    canonical = resolve_canonical_variant(
        session, store_id=store_id,
        external_product_id=str(external_id) if external_id else None,
        record=parsed,
    )
    if canonical.match is None and canonical.reason != "no_canonical_variant_match":
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method="canonical_database_matcher",
            reason=canonical.reason, unresolved_status="pending",
        )
        return ConnectorIngestionResult(
            raw_id, "pending", reason=canonical.reason,
        )

    if canonical.match is not None:
        resolved_variant_id = canonical.match.product_variant_id
        record_match(
            session, ingestion_raw_id=raw_id,
            product_variant_id=resolved_variant_id,
            method=canonical.match.method,
            confidence=canonical.match.confidence,
            reason=canonical.match.reason,
        )
        record_gtin_observation(
            session, product_variant_id=resolved_variant_id,
            value=(normalized.gtin_raw if normalized.gtin_validation_reason == "valid_gs1_gtin" else None),
            source=connector.store_key,
            market=source_store.country if source_store is not None else None,
            retailer_product_id=external_id,
        )
        validation = connector.validate_offer(parsed)
        if not validation.valid:
            return ConnectorIngestionResult(
                raw_id, "matched", product_variant_id=resolved_variant_id,
                reason=";".join(validation.errors),
            )
        if not raw_payload["currency_explicit"]:
            return ConnectorIngestionResult(
                raw_id, "matched", product_variant_id=resolved_variant_id,
                reason="currency_not_explicit_in_source",
            )
        if (
            not isinstance(normalized.price, Decimal)
            or not normalized.price.is_finite() or normalized.price <= 0
        ):
            return ConnectorIngestionResult(
                raw_id, "matched", product_variant_id=resolved_variant_id,
                reason="missing_or_invalid_price",
            )
        offer_id = promote_offer(
            session, ingestion_raw_id=raw_id, price=normalized.price,
            currency=normalized.currency, url=normalized.product_url or "",
            availability=normalized.availability or "",
            source=str(parsed.get("source") or f"{connector.store_key}_connector"),
            confidence=canonical.match.confidence,
        )
        return ConnectorIngestionResult(
            raw_id, "promoted", offer_id=offer_id,
            product_variant_id=resolved_variant_id,
        )

    legacy_match = resolve_legacy_catalog_match(matcher, normalized)
    if legacy_match.reason:
        record_match(
            session, ingestion_raw_id=raw_id, product_variant_id=None,
            method=f"{connector.store_key}_canonical_matcher",
            reason=legacy_match.reason, unresolved_status="pending",
        )
        return ConnectorIngestionResult(
            raw_id, "pending", reason=legacy_match.reason,
        )

    resolved = record_legacy_match(
        session, ingestion_raw_id=raw_id,
        legacy_product_id=legacy_match.legacy_product_id,
        legacy_variant_id=legacy_match.legacy_variant_id,
        method=f"{connector.store_key}_canonical_matcher",
        unresolved_status="pending",
    )
    if resolved is None:
        return ConnectorIngestionResult(
            raw_id, "pending",
            reason="legacy_catalog_id_mapping_not_found_or_inconsistent",
        )

    record_gtin_observation(
        session, product_variant_id=resolved.product_variant_id,
        value=(
            normalized.gtin_raw
            if normalized.gtin_validation_reason == "valid_gs1_gtin"
            else None
        ),
        source=connector.store_key,
        market=source_store.country if source_store is not None else None,
        retailer_product_id=external_id,
    )
    validation = connector.validate_offer(parsed)
    if not validation.valid:
        return ConnectorIngestionResult(
            raw_id, "matched", product_variant_id=resolved.product_variant_id,
            reason=";".join(validation.errors),
        )
    if not raw_payload["currency_explicit"]:
        return ConnectorIngestionResult(
            raw_id, "matched", product_variant_id=resolved.product_variant_id,
            reason="currency_not_explicit_in_source",
        )
    if (
        not isinstance(normalized.price, Decimal)
        or not normalized.price.is_finite() or normalized.price <= 0
    ):
        return ConnectorIngestionResult(
            raw_id, "matched", product_variant_id=resolved.product_variant_id,
            reason="missing_or_invalid_price",
        )

    offer_id = promote_offer(
        session, ingestion_raw_id=raw_id, price=normalized.price,
        currency=normalized.currency, url=normalized.product_url or "",
        availability=normalized.availability or "",
        source=str(parsed.get("source") or f"{connector.store_key}_connector"),
    )
    return ConnectorIngestionResult(
        raw_id, "promoted", offer_id=offer_id,
        product_variant_id=resolved.product_variant_id,
    )
