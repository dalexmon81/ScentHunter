"""Authenticated read-only operations summary for the catalog runtime."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Header
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.catalog_resources import APPROVED_STORE_SLUGS, _session_engine
from app.api.phase0_baseline import _authorize
from app.models import Brand, Fragrance, IngestionRun, ProductVariant, Store

router = APIRouter()


@router.get("/admin/operations/summary")
def operations_summary(authorization: str = Header(default="")):
    """Return aggregate connector, catalog and queue health without raw payloads."""
    _authorize(authorization)
    from app.search.catalog import _eligible_offer_rows

    now = datetime.now(timezone.utc)
    with Session(_session_engine()) as session:
        # PostgreSQL itself rejects accidental writes for the lifetime of this request.
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text("SET TRANSACTION READ ONLY"))

        stores = session.scalars(
            select(Store).where(Store.slug.in_(APPROVED_STORE_SLUGS))
            .order_by(Store.slug, Store.id)
        ).all()
        eligible = _eligible_offer_rows(session, now)
        publishable_by_store: dict[str, int] = {}
        for offer, store, _raw in eligible:
            if store.slug in APPROVED_STORE_SLUGS:
                publishable_by_store[store.slug] = publishable_by_store.get(store.slug, 0) + 1

        store_health = []
        for store in stores:
            latest_run = session.scalar(
                select(IngestionRun)
                .where(IngestionRun.store_id == store.id)
                .order_by(IngestionRun.started_at.desc(), IngestionRun.id.desc())
                .limit(1)
            )
            store_health.append({
                "name": store.name,
                "slug": store.slug,
                "status": store.status,
                "consecutive_failures": store.consecutive_failures,
                "quarantined": store.status == "quarantined" or store.quarantined_at is not None,
                "last_successful_sync_at": (
                    store.last_successful_sync_at.isoformat()
                    if store.last_successful_sync_at else None
                ),
                "latest_ingestion_run": ({
                    "status": latest_run.status,
                    "started_at": latest_run.started_at.isoformat(),
                    "finished_at": latest_run.finished_at.isoformat() if latest_run.finished_at else None,
                    "products_discovered": latest_run.products_discovered,
                    "offers_created": latest_run.offers_created,
                    "offers_updated": latest_run.offers_updated,
                    "offers_rejected": latest_run.offers_rejected,
                } if latest_run else None),
                "publishable_offers": publishable_by_store.get(store.slug, 0),
            })

        queue = [
            {"stage": stage, "status": status, "count": int(count)}
            for stage, status, count in session.execute(text(
                "SELECT stage, status, COUNT(*) FROM ingestion_queue_jobs "
                "GROUP BY stage, status ORDER BY stage, status"
            )).all()
        ]

        return {
            "report": "operations-summary",
            "generated_at": now.isoformat(),
            "read_only": True,
            "catalog": {
                "brands": session.scalar(select(func.count()).select_from(Brand)) or 0,
                "fragrances": session.scalar(select(func.count()).select_from(Fragrance)) or 0,
                "variants": session.scalar(select(func.count()).select_from(ProductVariant)) or 0,
                "publishable_offers": sum(publishable_by_store.values()),
            },
            "queue": queue,
            "stores": store_health,
            "totals": {
                "approved_stores": len(APPROVED_STORE_SLUGS),
                "stores_present": len(stores),
                "quarantined_stores": sum(row["quarantined"] for row in store_health),
                "queued_jobs": sum(row["count"] for row in queue if row["status"] == "queued"),
                "running_jobs": sum(row["count"] for row in queue if row["status"] == "running"),
                "failed_jobs": sum(row["count"] for row in queue if row["status"] == "failed"),
            },
        }
