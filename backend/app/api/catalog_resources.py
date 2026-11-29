"""Read-only catalog resource endpoints for the PostgreSQL runtime.

Products are canonical fragrances; commercial sizes/concentrations remain
separate ProductVariant records. Offers reuse the exact publication gate used
by catalog search so these endpoints cannot expose pending or stale rows.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import Brand, Fragrance, Offer, ProductVariant, Store
from app.pricing.offer_ranking import rank_offers

router = APIRouter(prefix="/api")


# Keep the public store directory aligned with the approved production worker
# allowlist. Diagnostic-only retailers must never appear as public stores.
APPROVED_STORE_SLUGS = (
    "bplatz",
    "deloox-be",
    "sabina-es",
    "easycosmetic-de",
    "parfumzentrum-de",
)


def _session_engine():
    from app.api.catalog_search import _engine

    return _engine()


def _page(limit: int, offset: int) -> dict:
    return {"limit": limit, "offset": offset}


def _enforce_read_only(session: Session) -> None:
    """Make PostgreSQL reject accidental writes in every public resource request."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET TRANSACTION READ ONLY"))


@router.get("/brands")
def list_brands(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    with Session(_session_engine()) as session:
        _enforce_read_only(session)
        total = session.scalar(select(func.count()).select_from(Brand)) or 0
        rows = session.scalars(
            select(Brand).order_by(Brand.name, Brand.id).offset(offset).limit(limit)
        ).all()
        return {
            "items": [
                {"id": str(row.id), "name": row.name, "slug": row.slug}
                for row in rows
            ],
            "count": total,
            **_page(limit, offset),
        }


@router.get("/stores")
def list_stores(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    with Session(_session_engine()) as session:
        _enforce_read_only(session)
        scope = Store.slug.in_(APPROVED_STORE_SLUGS)
        total = session.scalar(select(func.count()).select_from(Store).where(scope)) or 0
        rows = session.scalars(
            select(Store).where(scope).order_by(Store.name, Store.id).offset(offset).limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": str(row.id),
                    "name": row.name,
                    "slug": row.slug,
                    "domain": row.domain,
                    "country": row.country,
                    "currency": row.currency,
                    "status": row.status,
                    "reliability_score": (
                        str(row.reliability_score) if row.reliability_score is not None else None
                    ),
                    "last_successful_sync_at": (
                        row.last_successful_sync_at.isoformat()
                        if row.last_successful_sync_at is not None else None
                    ),
                    "quarantined_at": (
                        row.quarantined_at.isoformat() if row.quarantined_at is not None else None
                    ),
                }
                for row in rows
            ],
            "count": total,
            **_page(limit, offset),
        }


@router.get("/products")
def list_products(
    q: str | None = Query(default=None, min_length=1, max_length=120),
    brand: str | None = Query(default=None, min_length=1, max_length=180),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    statement = (
        select(Fragrance, Brand, func.count(ProductVariant.id).label("variant_count"))
        .join(Brand, Fragrance.brand_id == Brand.id)
        .outerjoin(ProductVariant, ProductVariant.fragrance_id == Fragrance.id)
        .group_by(Fragrance.id, Brand.id)
    )
    if q is not None:
        needle = q.strip().casefold()
        if not needle:
            raise HTTPException(status_code=422, detail="q must contain non-whitespace characters")
        statement = statement.where(
            func.lower(Fragrance.name).contains(needle, autoescape=True)
            | func.lower(Brand.name).contains(needle, autoescape=True)
        )
    if brand is not None:
        normalized_brand = brand.strip().casefold()
        if not normalized_brand:
            raise HTTPException(status_code=422, detail="brand must contain non-whitespace characters")
        statement = statement.where(Brand.slug == normalized_brand)

    with Session(_session_engine()) as session:
        _enforce_read_only(session)
        total_statement = select(func.count()).select_from(statement.order_by(None).subquery())
        total = session.scalar(total_statement) or 0
        rows = session.execute(
            statement.order_by(Brand.name, Fragrance.name, Fragrance.id)
            .offset(offset).limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": str(fragrance.id),
                    "name": fragrance.name,
                    "brand": {"id": str(brand_row.id), "name": brand_row.name, "slug": brand_row.slug},
                    "gender": fragrance.gender,
                    "family": fragrance.family,
                    "image_url": fragrance.image_url,
                    "variant_count": int(variant_count),
                }
                for fragrance, brand_row, variant_count in rows
            ],
            "count": total,
            **_page(limit, offset),
        }


@router.get("/offers")
def list_offers(
    variant_id: str | None = Query(default=None, min_length=1, max_length=36),
    store: str | None = Query(default=None, min_length=1, max_length=180),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """List only offers that pass the canonical public-search eligibility gate."""
    parsed_variant_id = None
    if variant_id is not None:
        try:
            parsed_variant_id = UUID(variant_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="variant_id must be a UUID") from None

    from app.search.catalog import _eligible_offer_rows

    with Session(_session_engine()) as session:
        _enforce_read_only(session)
        now = datetime.now(timezone.utc)
        eligible = _eligible_offer_rows(
            session, now, [parsed_variant_id] if parsed_variant_id is not None else None
        )
        items = []
        for offer, store_row, raw in eligible:
            if store_row.slug not in APPROVED_STORE_SLUGS:
                continue
            if store and store_row.slug != store.strip().casefold():
                continue
            variant = session.get(ProductVariant, offer.product_variant_id)
            if variant is None:
                continue
            fragrance = session.get(Fragrance, variant.fragrance_id)
            if fragrance is None:
                continue
            brand_row = session.get(Brand, fragrance.brand_id)
            if brand_row is None:
                continue
            items.append({
                "id": str(offer.id),
                "product": {
                    "id": str(fragrance.id),
                    "name": fragrance.name,
                    "brand": brand_row.name,
                },
                "variant": {
                    "id": str(variant.id),
                    "concentration": variant.concentration,
                    "size_ml": variant.size_ml,
                    "is_tester": variant.is_tester,
                    "is_refill": variant.is_refill,
                    "is_gift_set": variant.is_gift_set,
                    "is_mini": variant.is_mini,
                },
                "store": store_row.name,
                "store_slug": store_row.slug,
                "store_reliability_score": (
                    str(store_row.reliability_score)
                    if store_row.reliability_score is not None else None
                ),
                "url": offer.url,
                "price": str(offer.price),
                "currency": offer.currency,
                "shipping_cost": (
                    str(offer.shipping_cost) if offer.shipping_cost is not None else None
                ),
                "availability": offer.availability,
                "captured_at": offer.captured_at.isoformat(),
                "valid_until": offer.valid_until.isoformat() if offer.valid_until else None,
                "match_confidence": str(raw.match_confidence) if raw.match_confidence is not None else None,
            })

        items = rank_offers(items)
        total = len(items)
        return {"items": items[offset:offset + limit], "count": total, **_page(limit, offset)}
