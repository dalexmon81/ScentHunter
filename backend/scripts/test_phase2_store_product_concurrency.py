"""PostgreSQL integration test for concurrent retailer identity creation.

Runs only against the disposable PostgreSQL database provisioned by Phase 2 CI.
Two independent transactions are synchronized immediately before INSERT so they
race on the (store_id, external_product_id) unique constraint.
"""
from __future__ import annotations

import os
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

DATABASE_URL = os.environ.get("SCENTHUNTER_CATALOG_DATABASE_URL", "")
if not DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://")):
    raise SystemExit("REFUSED: a disposable PostgreSQL URL is required")
if os.environ.get("SCENTHUNTER_PHASE2_DISPOSABLE_DB") != "1":
    raise SystemExit("REFUSED: this test is restricted to isolated Phase 2 CI")

from app.models import IngestionRaw, Store, StoreProduct
from app.offers.persistence import stage_raw_offer

engine = create_engine(DATABASE_URL, pool_size=5, max_overflow=0, pool_pre_ping=True)
barrier = threading.Barrier(2, timeout=15)
thread_state = threading.local()


def synchronize_before_identity_insert(conn, cursor, statement, parameters, context, executemany):
    normalized = " ".join(statement.lower().split())
    if "insert into store_products" in normalized and not getattr(thread_state, "synchronized", False):
        thread_state.synchronized = True
        barrier.wait()


try:
    suffix = uuid.uuid4().hex
    store_id = uuid.uuid4()
    external_id = "concurrent-" + suffix
    with Session(engine) as session:
        session.add(Store(
            id=store_id,
            name="Phase 2 concurrency fixture",
            slug="phase2-concurrency-" + suffix,
            domain="phase2-concurrency.invalid",
            country="FR",
            currency="EUR",
            status="active",
        ))
        session.commit()

    event.listen(engine, "before_cursor_execute", synchronize_before_identity_insert)

    def stage_in_independent_transaction(index: int):
        with Session(engine) as session:
            raw_id = stage_raw_offer(
                session,
                store_id=store_id,
                external_product_id=external_id,
                raw_payload={"title": f"Concurrent observation {index}"},
            )
            session.commit()
            return raw_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        raw_ids = list(pool.map(stage_in_independent_transaction, (1, 2)))

    event.remove(engine, "before_cursor_execute", synchronize_before_identity_insert)

    with Session(engine) as session:
        products = list(session.scalars(select(StoreProduct).where(
            StoreProduct.store_id == store_id,
            StoreProduct.external_product_id == external_id,
        )))
        raws = [session.get(IngestionRaw, raw_id) for raw_id in raw_ids]
        assert len(products) == 1, f"expected one retailer identity, got {len(products)}"
        assert all(raw is not None for raw in raws), "one concurrent raw row is missing"
        assert all(raw.store_product_id == products[0].id for raw in raws), (
            "concurrent raw rows did not converge on the same StoreProduct"
        )
        print({
            "status": "PASS",
            "independent_transactions": 2,
            "store_products_created": len(products),
            "raw_rows_linked": len(raws),
            "shared_store_product_id": str(products[0].id),
        })
finally:
    try:
        event.remove(engine, "before_cursor_execute", synchronize_before_identity_insert)
    except Exception:
        pass
    engine.dispose()
