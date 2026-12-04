"""Conservative persistence helpers for retailer-observed GTIN evidence."""
from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.normalization import parse_gtin
from app.models import ProductVariant, ProductVariantGtin


def record_gtin_observation(
    session: Session,
    *,
    product_variant_id: UUID,
    value: Any,
    source: str,
    market: str | None = None,
    retailer_product_id: str | None = None,
) -> ProductVariantGtin | None:
    """Attach a valid retailer GTIN observation as pending, never auto-verified.

    If the code is already associated with another canonical variant, the
    observation is not attached. Raw formatting is retained in evidence while
    the indexed GTIN columns contain checksum-validated digits only.
    """
    parsed = parse_gtin(value)
    if not parsed.valid or parsed.normalized_gtin is None:
        return None
    source_name = str(source or "").strip()
    if not source_name:
        raise ValueError("GTIN evidence source is required")
    if len(source_name) > 80:
        source_name = source_name[:80]
    market_code = market.strip().upper() if isinstance(market, str) and market.strip() else None
    if market_code is not None and not re.fullmatch(r"[A-Z]{2}", market_code):
        raise ValueError("market must be a two-letter ISO country code")
    variant = session.get(ProductVariant, product_variant_id)
    if variant is None:
        raise ValueError("unknown product_variant_id")

    normalized = parsed.normalized_gtin
    legacy_owners = set(session.scalars(
        select(ProductVariant.id).where(ProductVariant.gtin == normalized)
    ).all())
    evidence_rows = session.scalars(
        select(ProductVariantGtin).where(
            ProductVariantGtin.normalized_gtin == normalized
        )
    ).all()
    owners = legacy_owners | {row.product_variant_id for row in evidence_rows}
    if any(owner != product_variant_id for owner in owners):
        return None

    for row in evidence_rows:
        if row.product_variant_id == product_variant_id:
            evidence = dict(row.evidence or {})
            observations = list(evidence.get("observations") or [])
            observation = {
                "source": source_name,
                "market": market_code,
                "source_value": parsed.source_value,
                "retailer_product_id": retailer_product_id,
            }
            if observation not in observations:
                observations.append(observation)
                evidence["observations"] = observations[-25:]
                row.evidence = evidence
                session.flush()
            return row

    row = ProductVariantGtin(
        product_variant_id=product_variant_id,
        gtin=normalized,
        normalized_gtin=normalized,
        market=market_code,
        source=source_name,
        verification_status="pending",
        is_primary=False,
        evidence={
            "source_value": parsed.source_value,
            "validation": parsed.reason,
            "retailer_product_id": retailer_product_id,
            "observations": [{
                "source": source_name,
                "market": market_code,
                "source_value": parsed.source_value,
                "retailer_product_id": retailer_product_id,
            }],
        },
    )
    session.add(row)
    session.flush()
    return row
