"""Repository helpers for retailer-specific product identity.

StoreProduct is the stable identity of one item at one retailer. It is
intentionally independent from canonical ProductVariant matching.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Store, StoreProduct


_ALLOWED_STATUSES = {
    "discovered", "active", "inactive", "unavailable", "quarantined", "unresolved",
}


def upsert_store_product(
    session: Session,
    *,
    store_id: UUID,
    external_product_id: str,
    canonical_url: str | None = None,
    raw_title: str | None = None,
    product_variant_id: UUID | None = None,
    status: str = "discovered",
    observed_at: datetime | None = None,
) -> StoreProduct:
    """Create or update one retailer item, without inventing canonical identity.

    Caller owns the transaction. Repeated observations update last_seen_at;
    first_seen_at is preserved. A missing variant never clears a prior verified
    association, while a supplied variant updates it explicitly.
    """
    external_id = str(external_product_id or "").strip()
    if not external_id:
        raise ValueError("external_product_id is required")
    if len(external_id) > 240:
        raise ValueError("external_product_id exceeds 240 characters")
    if status not in _ALLOWED_STATUSES:
        raise ValueError(f"invalid StoreProduct status: {status}")
    if canonical_url is not None and len(canonical_url) > 10000:
        raise ValueError("canonical_url is too long")
    if raw_title is not None and len(raw_title) > 10000:
        raise ValueError("raw_title is too long")
    observed = observed_at or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        raise ValueError("observed_at must be timezone-aware")
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")

    # Serialize updates to an existing retailer identity on databases that support row locks.
    # This keeps concurrent observations from moving last_seen_at backwards.
    row = session.scalar(select(StoreProduct).where(
        StoreProduct.store_id == store_id,
        StoreProduct.external_product_id == external_id,
    ).with_for_update().execution_options(populate_existing=True).limit(1))
    created = False
    if row is None:
        candidate = StoreProduct(
            store_id=store_id,
            external_product_id=external_id,
            canonical_url=canonical_url,
            raw_title=raw_title,
            product_variant_id=product_variant_id,
            status=status,
            first_seen_at=observed,
            last_seen_at=observed,
        )
        try:
            # A savepoint lets us recover from a competing worker inserting
            # the same retailer identity without aborting the caller's
            # transaction. The unique constraint remains the final arbiter.
            with session.begin_nested():
                session.add(candidate)
                session.flush()
            row = candidate
            created = True
        except IntegrityError:
            row = session.scalar(select(StoreProduct).where(
                StoreProduct.store_id == store_id,
                StoreProduct.external_product_id == external_id,
            ).with_for_update().execution_options(populate_existing=True).limit(1))
            if row is None:
                raise

    if not created:
        if canonical_url:
            row.canonical_url = canonical_url
        if raw_title:
            row.raw_title = raw_title
        if product_variant_id is not None:
            row.product_variant_id = product_variant_id
        # Discovery is an observation, not a lifecycle decision. Preserve
        # every established lifecycle state (including quarantine) until an
        # explicit lifecycle status is supplied.
        if status != "discovered":
            row.status = status
        previous_seen = row.last_seen_at
        if previous_seen.tzinfo is None:
            previous_seen = previous_seen.replace(tzinfo=timezone.utc)
        if observed > previous_seen:
            row.last_seen_at = observed
    session.flush()
    return row
