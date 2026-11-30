from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Store
from app.offers.persistence import stage_raw_offer


class DiscoveryEventIdentityTests(unittest.TestCase):
    def test_same_batch_retry_reuses_raw_event_and_later_batch_is_new(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as session, session.begin():
                store = Store(
                    name="Fixture Store",
                    slug="fixture-store",
                    currency="EUR",
                    status="active",
                )
                session.add(store)
                session.flush()
                payload = {
                    "title": "Fixture fragrance 100 ml",
                    "product_url": "https://shop.example/fragrance",
                }
                first = stage_raw_offer(
                    session, store_id=store.id, raw_payload=payload,
                    external_product_id="SKU-1", job_id="stable-batch-event",
                )
                replay = stage_raw_offer(
                    session, store_id=store.id, raw_payload=payload,
                    external_product_id="SKU-1", job_id="stable-batch-event",
                )
                next_batch = stage_raw_offer(
                    session, store_id=store.id, raw_payload=payload,
                    external_product_id="SKU-1", job_id="next-day-batch-event",
                )
                self.assertEqual(first, replay)
                self.assertNotEqual(first, next_batch)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
