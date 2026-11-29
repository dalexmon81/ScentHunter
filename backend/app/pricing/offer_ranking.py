"""Deterministic, transparent ranking for comparable published retailer offers.

This is deliberately lexicographic rather than a weighted score. The project
has no calibrated ranking dataset yet, so arbitrary weights would imply a
precision we have not measured. Unknown shipping is never treated as zero.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _timestamp(value: Any) -> float:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return float("-inf")
    else:
        return float("-inf")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).timestamp()


def comparison_price(price: Any, shipping_cost: Any) -> Decimal | None:
    """Return product price plus declared shipping, or None if not comparable."""
    product = _decimal(price)
    shipping = _decimal(shipping_cost)
    if product is None or product <= 0 or shipping is None or shipping < 0:
        return None
    return product + shipping


def offer_ranking_key(offer: Mapping[str, Any]) -> tuple:
    """Sort in-stock offers first, then transparent comparable cost and quality.

    Priority:
    1. In-stock before out-of-stock.
    2. Offers with a declared shipping cost before offers with unknown shipping.
    3. Lowest product price + declared shipping (base price only if all shipping
       is unknown; unknown shipping is never silently treated as zero).
    4. Newest observation, then store reliability, then match confidence.
    5. Stable store-name tie-break.
    """
    availability = str(offer.get("availability") or "").strip().lower()
    stock_rank = 0 if availability == "in_stock" else 1

    price = _decimal(offer.get("price"))
    shipping = _decimal(offer.get("shipping_cost"))
    shipping_known = shipping is not None and shipping >= 0
    if price is None or price <= 0:
        cost = Decimal("Infinity")
    else:
        cost = price + shipping if shipping_known else price

    reliability = _decimal(offer.get("store_reliability_score"))
    confidence = _decimal(offer.get("match_confidence"))
    timestamp = _timestamp(offer.get("captured_at"))

    return (
        stock_rank,
        0 if shipping_known else 1,
        cost,
        -timestamp,
        -(reliability if reliability is not None else Decimal("-1")),
        -(confidence if confidence is not None else Decimal("-1")),
        str(offer.get("store") or "").casefold(),
    )


def rank_offers(offers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a new list; caller-owned offer dictionaries are not modified."""
    return sorted(offers, key=offer_ranking_key)
