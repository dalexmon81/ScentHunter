from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, IngestionRun, Offer, Store
from app.connectors.base import ConnectorUnavailable, DiscoveredProduct, DiscoveryPage
from app.offers.ingestion import ConnectorIngestionResult
from app.workers import notino_runtime
from app.workers.runtime import clear_handlers, get_handler


class FakeNotinoConnector:
    store_key = "notino"
    async def discover_products(self, *, cursor=None, limit=100):
        return (
            DiscoveredProduct(
                external_product_id="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/",
                product_url="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123",
                raw_payload={"external_product_id": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/"},
            ),
        )

    async def discover_page(self, *, cursor=None, limit=100):
        items = await self.discover_products(cursor=cursor, limit=limit)
        return DiscoveryPage(items=items)

    async def fetch_product(self, external_product_id):
        if external_product_id != "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/":
            return None
        return {
            "external_product_id": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/",
            "title": "Dior Sauvage Eau de Parfum 100 ml",
            "price": "89.90",
            "currency": "EUR",
            "currency_explicit": True,
            "availability": "in_stock",
            "product_url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123",
            "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123",
        }


class NotinoWorkerRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as session, session.begin():
            self.store = Store(
                name="Notino.fr",
                slug="notino-fr",
                domain="notino.fr",
                country="FR",
                currency="EUR",
                status="active",
            )
            session.add(self.store)
            session.flush()
            self.store_id = self.store.id
        self.patches = [
            patch.object(notino_runtime, "_sessions", return_value=self.sessions),
            patch.object(notino_runtime, "_connector", return_value=FakeNotinoConnector()),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        clear_handlers()
        self.engine.dispose()

    def test_discovery_queues_all_products_without_legacy_prefilter(self):
        with patch.object(notino_runtime, "enqueue_offer_fetch") as enqueue_fetch:
            result = notino_runtime.handle_notino_discovery({
                "store_id": str(self.store_id),
                "limit": 10,
            })
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["products_discovered"], 1)
        self.assertEqual(result["fetch_jobs_queued"], 1)
        self.assertEqual(result["products_not_queued"], 0)
        enqueue_fetch.assert_called_once_with(self.store_id, "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/")
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "completed")
            self.assertEqual(run.products_discovered, 1)

    def test_fixed_provider_page_size_overrides_generic_worker_limit(self):
        class FixedPageConnector(FakeNotinoConnector):
            page_size = 24

            async def discover_page(self, *, cursor=None, limit=100):
                self.received_limit = limit
                return DiscoveryPage(
                    items=(DiscoveredProduct(
                        external_product_id="987654",
                        product_url="https://www.notino.fr/dior/sauvage/p-987654/",
                    ),),
                    next_cursor="2",
                    has_more=True,
                )

        connector = FixedPageConnector()
        with patch.object(notino_runtime, "_connector", return_value=connector), patch.object(
            notino_runtime, "enqueue_offer_fetch"
        ), patch.object(notino_runtime, "enqueue_discovery") as enqueue_next:
            result = notino_runtime.handle_notino_discovery({
                "store_id": str(self.store_id),
                "limit": 500,
            })

        self.assertEqual(connector.received_limit, 24)
        self.assertEqual(result["next_cursor"], "2")
        enqueue_next.assert_called_once_with(
            self.store_id, cursor="2", limit=24
        )

    def test_discovery_passes_opaque_page_cursor_through_shared_dispatch(self):
        class OpaqueCursorConnector(FakeNotinoConnector):
            async def discover_products(self, *, cursor=None, limit=100):
                raise AssertionError("worker must consume discover_page, not discover_products")

            async def discover_page(self, *, cursor=None, limit=100):
                self.received_cursor = cursor
                return DiscoveryPage(
                    items=(DiscoveredProduct(
                        external_product_id="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-opaque/",
                        product_url="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-opaque",
                    ),),
                    next_cursor="opaque-next-token",
                    has_more=True,
                )

        connector = OpaqueCursorConnector()
        with patch.object(notino_runtime, "_connector", return_value=connector), patch.object(notino_runtime, "enqueue_offer_fetch") as enqueue_fetch, patch.object(notino_runtime, "enqueue_discovery") as enqueue_next:
            result = notino_runtime.handle_notino_discovery({
                "store_id": str(self.store_id),
                "cursor": "opaque-start-token",
                "limit": 10,
            })

        self.assertEqual(connector.received_cursor, "opaque-start-token")
        self.assertEqual(result["next_cursor"], "opaque-next-token")
        enqueue_fetch.assert_called_once_with(self.store_id, "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-opaque/")
        enqueue_next.assert_called_once_with(
            self.store_id, cursor="opaque-next-token", limit=10
        )

    def test_discovery_reports_products_that_failed_to_queue(self):
        with patch.object(notino_runtime, "enqueue_offer_fetch", side_effect=RuntimeError("queue unavailable")):
            result = notino_runtime.handle_notino_discovery({
                "store_id": str(self.store_id),
                "limit": 10,
            })
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["fetch_jobs_queued"], 0)
        self.assertEqual(result["products_not_queued"], 1)
        self.assertIn("queue unavailable", result["errors"][0])

    def test_fetch_persists_result_and_tracks_created_offer(self):
        fake_result = ConnectorIngestionResult(
            ingestion_raw_id=uuid4(),
            status="promoted",
            offer_id=uuid4(),
            product_variant_id=uuid4(),
        )
        with patch.object(notino_runtime, "persist_connector_record", return_value=fake_result) as persist:
            result = notino_runtime.handle_notino_fetch({
                "store_id": str(self.store_id),
                "external_product_id": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/",
            })
        self.assertEqual(result["status"], "promoted")
        persisted_record = persist.call_args.kwargs["raw_record"]
        self.assertEqual(persisted_record["_connector_provenance"]["connector_key"], "notino")
        self.assertEqual(persisted_record["_connector_provenance"]["external_product_id"], "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/")
        self.assertTrue(persisted_record["_connector_provenance"]["retrieved_at"])
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "completed")
            self.assertEqual(run.products_discovered, 1)
            self.assertEqual(run.offers_created, 1)
            self.assertEqual(run.offers_rejected, 0)

    def test_fetch_counts_only_explicit_rejections_and_distinguishes_updates(self):
        from types import SimpleNamespace

        statuses = ("promoted", "promoted", "pending", "matched", "rejected")
        with self.sessions() as session, session.begin():
            session.add(Offer(
                store_id=self.store_id, external_product_id="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-0/",
                url="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-0/", price=20,
                currency="EUR", availability="in_stock", source="fixture", status="active",
            ))
        extracted = tuple(
            SimpleNamespace(
                external_product_id=f"https://www.notino.fr/dior/sauvage-eau-de-parfum/p-{index}/",
                raw_payload={"external_product_id": f"https://www.notino.fr/dior/sauvage-eau-de-parfum/p-{index}/"},
                provenance=SimpleNamespace(as_dict=lambda key=f"https://www.notino.fr/dior/sauvage-eau-de-parfum/p-{index}/": {
                    "connector_key": "notino",
                    "external_product_id": key,
                    "retrieved_at": "2026-12-04T00:00:00+00:00",
                }),
            )
            for index in range(len(statuses))
        )
        persisted = [
            ConnectorIngestionResult(
                ingestion_raw_id=uuid4(), status=status,
                offer_id=uuid4() if status == "promoted" else None,
                product_variant_id=uuid4() if status == "promoted" else None,
                reason=None if status == "promoted" else f"{status}_reason",
            )
            for status in statuses
        ]

        async def fake_extract(*args):
            return extracted

        with patch.object(notino_runtime, "extract_offer_records", new=fake_extract), patch.object(
            notino_runtime, "persist_connector_record", side_effect=persisted
        ):
            result = notino_runtime.handle_notino_fetch({
                "store_id": str(self.store_id),
                "external_product_id": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-parent/",
            })

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["offers_processed"], 5)
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "partial")
            self.assertEqual(run.offers_created, 1)
            self.assertEqual(run.offers_updated, 1)
            self.assertEqual(run.offers_rejected, 1)
            self.assertEqual(len(run.errors), 1)
            self.assertIn("pending_reason;matched_reason;rejected_reason", run.errors[0])

    def test_refresh_worker_uses_direct_capture_time_and_keeps_product_identity(self):
        from datetime import datetime, timezone
        from app.connectors.notino_public import NotinoPublicStorefrontConnector

        external_id = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123/"
        with self.sessions() as session, session.begin():
            offer = Offer(
                store_id=self.store_id,
                external_product_id=external_id,
                url=external_id,
                price="69.90",
                currency="EUR",
                availability="in_stock",
                source="notino_public_storefront",
                status="active",
            )
            session.add(offer)
            session.flush()
            offer_id = offer.id

        captured_at = datetime.now(timezone.utc).isoformat()
        observation = {
            "external_product_id": external_id,
            "product_url": external_id,
            "url": external_id,
            "price": "78.50",
            "currency": "EUR",
            "currency_explicit": True,
            "availability": "in_stock",
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "brand": "Dior",
            "size_ml": 100,
            "concentration": "Eau de Parfum",
            "gtin": "3348901368247",
            "sku": "SAUVAGE100",
            "captured_at": captured_at,
            "source": "notino_public_storefront",
        }

        connector = NotinoPublicStorefrontConnector()

        async def fetch_price_and_stock(_external_id):
            return dict(observation)

        with patch.object(connector, "fetch_price_and_stock", new=fetch_price_and_stock), patch.object(
            notino_runtime, "_connector", return_value=connector
        ), patch.object(
            notino_runtime, "refresh_offer_observation", return_value=offer_id
        ) as refresh:
            result = notino_runtime.handle_notino_refresh({
                "store_id": str(self.store_id),
                "external_product_id": external_id,
            })

        self.assertEqual(result["status"], "refreshed")
        refresh_kwargs = refresh.call_args.kwargs
        self.assertEqual(refresh_kwargs["source"], "notino_public_storefront")
        self.assertTrue(refresh_kwargs["currency_explicit"])
        self.assertEqual(refresh_kwargs["observation"]["captured_at"], captured_at)
        self.assertEqual(refresh_kwargs["observation"]["product_url"], external_id)
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "completed")
            self.assertEqual(run.offers_updated, 1)

    def test_unknown_store_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "active notino-fr"):
            notino_runtime.handle_notino_discovery({
                "store_id": str(uuid4()),
                "limit": 10,
            })

    def test_feed_outage_updates_connector_health_without_publishing(self):
        class BrokenConnector(FakeNotinoConnector):
            async def discover_products(self, *, cursor=None, limit=100):
                raise ConnectorUnavailable("feed timeout")

        with patch.object(notino_runtime, "_connector", return_value=BrokenConnector()):
            with self.assertRaisesRegex(ConnectorUnavailable, "feed timeout"):
                notino_runtime.handle_notino_discovery({
                    "store_id": str(self.store_id),
                    "limit": 10,
                })
        with self.sessions() as session:
            store = session.get(Store, self.store_id)
            self.assertEqual(store.consecutive_failures, 1)
            self.assertEqual(store.last_connector_error, "feed timeout")
            self.assertEqual(store.status, "active")

    def test_worker_bootstrap_registers_notino_discovery_and_fetch(self):
        notino_runtime.register_notino_handlers()
        self.assertIs(get_handler("discover"), notino_runtime.handle_notino_discovery)
        self.assertIs(get_handler("fetch"), notino_runtime.handle_notino_fetch)
        self.assertIs(get_handler("refresh"), notino_runtime.handle_notino_refresh)


if __name__ == "__main__":
    unittest.main()
