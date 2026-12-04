from __future__ import annotations

import unittest
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Brand, Fragrance, Offer, PriceHistory, ProductVariant, Store, IngestionRaw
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
                          external_product_id="https://www.notino.fr/p/123", url="https://www.notino.fr/p/123",
                          price=Decimal("89.90"), currency="EUR", availability="in_stock",
                          source="notino_public_storefront", status="active")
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
                source="legacy_feed", currency_explicit=True,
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

    def test_direct_notino_refresh_uses_capture_time_without_inventing_source_time(self):
        with self.sessions() as session, session.begin():
            result = refresh_offer_observation(
                session, offer_id=self.offer_id,
                observation={
                    "price": "78.50", "currency": "EUR",
                    "availability": "in_stock",
                    "product_url": "https://www.notino.fr/p/123",
                    "captured_at": "2026-12-04T12:00:00+00:00",
                },
                source="notino_public_storefront", currency_explicit=True,
            )
            self.assertEqual(result, self.offer_id)
        with self.sessions() as session:
            offer = session.get(Offer, self.offer_id)
            raw = session.scalar(select(IngestionRaw).where(
                IngestionRaw.id == offer.ingestion_raw_id
            ))
            self.assertEqual(offer.price, Decimal("78.50"))
            self.assertEqual(offer.captured_at.isoformat(), "2026-12-04T12:00:00")
            self.assertEqual(raw.raw_payload["source"], "notino_public_storefront")
            self.assertNotIn("source_updated_at", raw.raw_payload)

    def test_direct_notino_offer_can_be_promoted_without_feed_timestamp(self):
        from app.offers.persistence import promote_offer

        with self.sessions() as session, session.begin():
            offer = session.get(Offer, self.offer_id)
            raw = IngestionRaw(
                store_id=offer.store_id,
                external_product_id=offer.external_product_id,
                raw_payload={
                    "source": "notino_public_storefront",
                    "captured_at": "2026-12-04T12:00:00+00:00",
                    "currency_explicit": True,
                },
                status="matched",
                product_variant_id=offer.product_variant_id,
                match_method="canonical_gtin",
                match_confidence=Decimal("0.99"),
            )
            session.add(raw)
            session.flush()
            promoted_id = promote_offer(
                session, ingestion_raw_id=raw.id,
                price=Decimal("78.50"), currency="EUR",
                url="https://www.notino.fr/p/123",
                availability="in_stock", source="notino_public_storefront",
                confidence=Decimal("0.99"),
            )
            self.assertEqual(promoted_id, self.offer_id)
        with self.sessions() as session:
            offer = session.get(Offer, self.offer_id)
            raw = session.scalar(select(IngestionRaw).where(
                IngestionRaw.id == offer.ingestion_raw_id
            ))
            self.assertEqual(offer.price, Decimal("78.50"))
            self.assertEqual(offer.captured_at.isoformat(), "2026-12-04T12:00:00")
            self.assertIsNotNone(offer.store_product_id)
            self.assertEqual(raw.status, "promoted")


    def test_apish_refresh_uses_uncached_provider_fetch_time(self):
        from datetime import datetime, timezone
        observed_at = datetime.now(timezone.utc).isoformat()
        with self.sessions() as session, session.begin():
            result = refresh_offer_observation(
                session, offer_id=self.offer_id,
                observation={
                    "price": "77.50", "currency": "EUR",
                    "availability": "in_stock",
                    "product_url": "https://www.notino.fr/p/123",
                    "provider_fetched_at": observed_at,
                    "provider_cached": False,
                },
                source="api_sh_notino", currency_explicit=True,
            )
            self.assertEqual(result, self.offer_id)
        with self.sessions() as session:
            offer = session.get(Offer, self.offer_id)
            raw = session.scalar(select(IngestionRaw).where(
                IngestionRaw.id == offer.ingestion_raw_id
            ))
            self.assertEqual(offer.captured_at.isoformat(), observed_at.replace("+00:00", ""))
            self.assertEqual(raw.raw_payload["source"], "api_sh_notino")
            self.assertNotIn("source_updated_at", raw.raw_payload)

    def test_apish_refresh_rejects_cached_or_stale_provider_observation(self):
        from datetime import datetime, timedelta, timezone
        stale_at = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        with self.sessions() as session, session.begin():
            with self.assertRaisesRegex(ValueError, "missing verified source timestamp"):
                refresh_offer_observation(
                    session, offer_id=self.offer_id,
                    observation={
                        "price": "77.50", "currency": "EUR",
                        "availability": "in_stock",
                        "provider_fetched_at": stale_at,
                        "provider_cached": False,
                    },
                    source="api_sh_notino", currency_explicit=True,
                )
        with self.sessions() as session, session.begin():
            with self.assertRaisesRegex(ValueError, "missing verified source timestamp"):
                refresh_offer_observation(
                    session, offer_id=self.offer_id,
                    observation={
                        "price": "77.50", "currency": "EUR",
                        "availability": "in_stock",
                        "provider_fetched_at": datetime.now(timezone.utc).isoformat(),
                        "provider_cached": True,
                    },
                    source="api_sh_notino", currency_explicit=True,
                )

    def test_apish_offer_promotion_uses_provider_fetch_time_and_store_product(self):
        from datetime import datetime, timezone
        from app.offers.persistence import promote_offer
        observed_at = datetime.now(timezone.utc).isoformat()
        with self.sessions() as session, session.begin():
            offer = session.get(Offer, self.offer_id)
            raw = IngestionRaw(
                store_id=offer.store_id,
                external_product_id="987654",
                raw_payload={
                    "source": "api_sh_notino",
                    "provider_fetched_at": observed_at,
                    "provider_cached": False,
                    "currency_explicit": True,
                    "product_url": "https://www.notino.fr/dior/sauvage/p-987654/",
                },
                status="matched",
                product_variant_id=offer.product_variant_id,
                match_method="gtin_exact",
                match_confidence=Decimal("1.0"),
            )
            session.add(raw)
            session.flush()
            promoted_id = promote_offer(
                session, ingestion_raw_id=raw.id,
                price=Decimal("75.00"), currency="EUR",
                url="https://www.notino.fr/dior/sauvage/p-987654/",
                availability="in_stock", source="api_sh_notino",
                confidence=Decimal("1.0"),
            )
            self.assertNotEqual(promoted_id, self.offer_id)
            self.assertIsNotNone(raw.store_product_id)
        with self.sessions() as session:
            promoted = session.get(Offer, promoted_id)
            self.assertEqual(promoted.external_product_id, "987654")
            self.assertEqual(promoted.captured_at.isoformat(), observed_at.replace("+00:00", ""))
            self.assertIsNotNone(promoted.store_product_id)

    def test_apish_offer_promotion_rejects_stale_or_cached_observation(self):
        from datetime import datetime, timedelta, timezone
        from app.offers.persistence import PromotionRejected, promote_offer
        stale_at = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        with self.sessions() as session, session.begin():
            offer = session.get(Offer, self.offer_id)
            raw = IngestionRaw(
                store_id=offer.store_id,
                external_product_id="987655",
                raw_payload={
                    "source": "api_sh_notino",
                    "provider_fetched_at": stale_at,
                    "provider_cached": False,
                    "currency_explicit": True,
                },
                status="matched",
                product_variant_id=offer.product_variant_id,
                match_method="gtin_exact",
                match_confidence=Decimal("1.0"),
            )
            session.add(raw)
            session.flush()
            with self.assertRaisesRegex(PromotionRejected, "missing_retailer_source_updated_at"):
                promote_offer(
                    session, ingestion_raw_id=raw.id,
                    price=Decimal("75.00"), currency="EUR",
                    url="https://www.notino.fr/dior/sauvage/p-987655/",
                    availability="in_stock", source="api_sh_notino",
                    confidence=Decimal("1.0"),
                )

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
