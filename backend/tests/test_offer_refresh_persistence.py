from __future__ import annotations

import unittest
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Brand, Fragrance, Offer, PriceHistory, ProductVariant, Store, IngestionRaw, StoreProduct
from app.pricing.offer_refresh import refresh_offer_observation


class OfferRefreshPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as session, session.begin():
            store = Store(name="Notino.fr", slug="notino-fr", country="FR", currency="EUR", status="active")
            brand = Brand(name="Dior", slug="dior", normalized_name="dior")
            session.add_all([store, brand])
            session.flush()
            fragrance = Fragrance(brand_id=brand.id, name="Sauvage", slug="sauvage")
            session.add(fragrance)
            session.flush()
            variant = ProductVariant(fragrance_id=fragrance.id, concentration="EDP", size_ml=100,
                                     canonical_key="dior|sauvage|edp|100")
            session.add(variant)
            session.flush()
            offer = Offer(store_id=store.id, product_variant_id=variant.id,
                          external_product_id="CJ-123", url="https://www.notino.fr/p/123",
                          price=Decimal("89.90"), currency="EUR", availability="in_stock",
                          source="cj_feed", status="active")
            session.add(offer)
            session.flush()
            self.offer_id = offer.id

    def tearDown(self):
        self.engine.dispose()

    def test_legacy_service_import_is_same_implementation(self):
        from app.services.offer_refresh import refresh_offer_observation as legacy_refresh
        from app.pricing.offer_refresh import refresh_offer_observation as canonical_refresh
        self.assertIs(legacy_refresh, canonical_refresh)

    def test_refresh_updates_current_offer_and_appends_history(self):
        with self.sessions() as session, session.begin():
            result = refresh_offer_observation(
                session, offer_id=self.offer_id,
                observation={"price": "79.90", "currency": "EUR",
                             "availability": "out_of_stock",
                             "product_url": "https://www.notino.fr/p/123",
                             "source_updated_at": "2026-11-24T04:00:00+00:00"},
                source="authorized_cj_feed", currency_explicit=True,
            )
            self.assertEqual(result, self.offer_id)
        with self.sessions() as session:
            offer = session.get(Offer, self.offer_id)
            history = session.scalars(select(PriceHistory).where(
                PriceHistory.offer_id == self.offer_id
            )).all()
            raw = session.scalar(select(IngestionRaw).where(
                IngestionRaw.id == offer.ingestion_raw_id
            ))
            self.assertEqual(offer.price, Decimal("79.90"))
            self.assertEqual(offer.availability, "out_of_stock")
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0].price, Decimal("79.90"))
            self.assertEqual(raw.status, "promoted")
            self.assertIs(raw.raw_payload["currency_explicit"], True)
            self.assertIsNotNone(offer.store_product_id)
            self.assertEqual(raw.store_product_id, offer.store_product_id)
            store_product = session.get(StoreProduct, offer.store_product_id)
            self.assertEqual(store_product.external_product_id, "CJ-123")
            self.assertEqual(store_product.product_variant_id, offer.product_variant_id)
            self.assertEqual(store_product.status, "active")

    def test_same_job_replay_does_not_duplicate_history_but_new_job_does(self):
        observation = {
            "price": "79.90", "currency": "EUR",
            "availability": "in_stock",
            "product_url": "https://www.notino.fr/p/123",
            "source_updated_at": "2026-11-24T04:00:00+00:00",
        }
        for _ in range(2):
            with self.sessions() as session, session.begin():
                refresh_offer_observation(
                    session, offer_id=self.offer_id, observation=observation,
                    source="authorized_cj_feed", currency_explicit=True,
                    job_id="stable-refresh-job-1",
                )
        with self.sessions() as session:
            self.assertEqual(session.query(PriceHistory).filter_by(
                offer_id=self.offer_id
            ).count(), 1)
            first_raw_id = session.get(Offer, self.offer_id).ingestion_raw_id
            self.assertEqual(session.query(IngestionRaw).filter_by(
                idempotency_key=f"stable-refresh-job-1:ingestion_raw:{session.get(Offer, self.offer_id).store_id}:CJ-123"
            ).count(), 1)

        newer_observation = {**observation, "price": "69.90"}
        with self.sessions() as session, session.begin():
            refresh_offer_observation(
                session, offer_id=self.offer_id, observation=newer_observation,
                source="authorized_cj_feed", currency_explicit=True,
                job_id="stable-refresh-job-2",
            )
        # A late retry of job 1 must not restore its older 79.90 snapshot.
        with self.sessions() as session, session.begin():
            refresh_offer_observation(
                session, offer_id=self.offer_id, observation=observation,
                source="authorized_cj_feed", currency_explicit=True,
                job_id="stable-refresh-job-1",
            )
        with self.sessions() as session:
            rows = session.query(PriceHistory).filter_by(offer_id=self.offer_id).all()
            self.assertEqual(session.get(Offer, self.offer_id).price, Decimal("69.90"))
            self.assertEqual(len(rows), 2)
            self.assertEqual(
                {row.idempotency_key for row in rows},
                {
                    f"stable-refresh-job-1:offer:{self.offer_id}",
                    f"stable-refresh-job-2:offer:{self.offer_id}",
                },
            )
            second_raw_id = session.get(Offer, self.offer_id).ingestion_raw_id
            self.assertNotEqual(first_raw_id, second_raw_id)
            self.assertEqual(session.query(IngestionRaw).filter_by(
                external_product_id="CJ-123"
            ).count(), 2)

    def test_refresh_rejects_currency_not_explicit_in_source(self):
        with self.sessions() as session, session.begin():
            with self.assertRaisesRegex(ValueError, "currency must be explicit"):
                refresh_offer_observation(
                    session, offer_id=self.offer_id,
                    observation={"price": "79.90", "currency": "EUR",
                                 "availability": "in_stock"},
                    source="authorized_cj_feed", currency_explicit=False,
                )

    def test_refresh_rejects_missing_or_ambiguous_stock(self):
        with self.sessions() as session, session.begin():
            with self.assertRaisesRegex(ValueError, "availability must be explicit"):
                refresh_offer_observation(
                    session, offer_id=self.offer_id,
                    observation={"price": "79.90", "currency": "EUR",
                                 "availability": "unknown"},
                    source="authorized_cj_feed", currency_explicit=True,
                )

    def test_refresh_rejects_currency_change_for_manual_review(self):
        with self.sessions() as session, session.begin():
            with self.assertRaisesRegex(ValueError, "currency changed"):
                refresh_offer_observation(
                    session, offer_id=self.offer_id,
                    observation={"price": "79.90", "currency": "USD",
                                 "availability": "in_stock"},
                    source="authorized_cj_feed", currency_explicit=True,
                )


if __name__ == "__main__":
    unittest.main()
