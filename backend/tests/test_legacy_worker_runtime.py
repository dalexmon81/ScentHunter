from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.connectors.base import DiscoveredProduct, DiscoveryPage
from app.models import Base, IngestionRun, Offer, Store
from app.offers.ingestion import ConnectorIngestionResult
from app.workers import legacy_runtime, notino_runtime


class FakeLegacyConnector:
    store_key = "deloox"

    async def discover_products(self, *, cursor=None, limit=100):
        return (
            DiscoveredProduct(
                external_product_id="https://www.deloox.be/product/123",
                product_url="https://www.deloox.be/product/123",
                raw_payload={"url": "https://www.deloox.be/product/123"},
            ),
        )

    async def discover_page(self, *, cursor=None, limit=100):
        return DiscoveryPage(
            items=await self.discover_products(cursor=cursor, limit=limit),
            has_more=False,
        )

    async def fetch_product(self, external_product_id):
        return {
            "external_product_id": external_product_id,
            "name": "Dior Sauvage Eau de Parfum 100 ml",
            "url": external_product_id,
            "price_num": 89.9,
            "currency": "EUR",
            "availability": "in_stock",
            "raw_data": {"jsonld": {"offers": {"priceCurrency": "EUR"}}},
        }


class LegacyWorkerRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.sessions() as session, session.begin():
            self.store = Store(
                name="Deloox.be", slug="deloox-be", domain="www.deloox.be",
                country="BE", currency="EUR", status="active",
            )
            session.add(self.store)
            session.flush()
            self.store_id = self.store.id

    def tearDown(self):
        self.engine.dispose()

    def test_legacy_discovery_stages_candidates_for_shared_canonical_gate(self):
        patches = [
            patch.object(notino_runtime, "_sessions", return_value=self.sessions),
            patch.object(legacy_runtime, "build_store_connector", return_value=FakeLegacyConnector()),
            patch.object(legacy_runtime, "enqueue_offer_fetch"),
        ]
        started = [item.start() for item in patches]
        enqueue_fetch = started[-1]
        try:
            result = legacy_runtime.handle_legacy_discovery({
                "store_id": str(self.store_id), "limit": 10,
            })
        finally:
            for item in reversed(patches):
                item.stop()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["store"], "deloox-be")
        self.assertEqual(result["products_discovered"], 1)
        self.assertEqual(result["fetch_jobs_queued"], 1)
        self.assertNotIn("canonical_candidates_skipped", result)
        enqueue_fetch.assert_called_once_with(
            self.store_id, "https://www.deloox.be/product/123"
        )
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "completed")
            self.assertEqual(run.products_discovered, 1)

    def test_legacy_fetch_uses_shared_catalog_persistence_gate(self):
        fake_result = ConnectorIngestionResult(
            ingestion_raw_id=uuid4(), status="promoted",
            offer_id=uuid4(), product_variant_id=uuid4(),
        )
        patches = [
            patch.object(notino_runtime, "_sessions", return_value=self.sessions),
            patch.object(notino_runtime, "_matcher", return_value=object()),
            patch.object(legacy_runtime, "build_store_connector", return_value=FakeLegacyConnector()),
            patch.object(legacy_runtime, "persist_connector_record", return_value=fake_result),
        ]
        started = [item.start() for item in patches]
        persist = started[-1]
        try:
            result = legacy_runtime.handle_legacy_fetch({
                "store_id": str(self.store_id),
                "external_product_id": "https://www.deloox.be/product/123",
            })
        finally:
            for item in reversed(patches):
                item.stop()
        self.assertEqual(result["status"], "promoted")
        self.assertEqual(result["store"], "deloox-be")
        persist.assert_called_once()
        persisted_record = persist.call_args.kwargs["raw_record"]
        self.assertEqual(persisted_record["_connector_provenance"]["connector_key"], "deloox")
        self.assertEqual(
            persisted_record["_connector_provenance"]["external_product_id"],
            "https://www.deloox.be/product/123",
        )
        self.assertTrue(persisted_record["_connector_provenance"]["retrieved_at"])
        with self.sessions() as session:
            run = session.get(IngestionRun, __import__("uuid").UUID(result["run_id"]))
            self.assertEqual(run.status, "completed")
            self.assertEqual(run.offers_created, 1)


    def test_legacy_fetch_counts_only_explicit_rejections_and_distinguishes_updates(self):
        from types import SimpleNamespace

        external_ids = ("legacy-new", "legacy-existing", "legacy-pending", "legacy-matched", "legacy-rejected")
        statuses = ("promoted", "promoted", "pending", "matched", "rejected")
        with self.sessions() as session, session.begin():
            session.add(Offer(
                store_id=self.store_id, external_product_id="legacy-existing",
                url="https://www.deloox.be/product/existing", price=20,
                currency="EUR", availability="in_stock", source="fixture", status="active",
            ))
        extracted = tuple(
            SimpleNamespace(
                external_product_id=external_id,
                raw_payload={"external_product_id": external_id},
                provenance=SimpleNamespace(as_dict=lambda key=external_id: {
                    "connector_key": "deloox",
                    "external_product_id": key,
                    "retrieved_at": "2026-12-04T00:00:00+00:00",
                }),
            )
            for external_id in external_ids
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

        patches = [
            patch.object(notino_runtime, "_sessions", return_value=self.sessions),
            patch.object(notino_runtime, "_matcher", return_value=object()),
            patch.object(legacy_runtime, "build_store_connector", return_value=FakeLegacyConnector()),
            patch.object(legacy_runtime, "extract_offer_records", new=fake_extract),
            patch.object(legacy_runtime, "persist_connector_record", side_effect=persisted),
        ]
        for item in patches:
            item.start()
        try:
            result = legacy_runtime.handle_legacy_fetch({
                "store_id": str(self.store_id),
                "external_product_id": "parent-product",
            })
        finally:
            for item in reversed(patches):
                item.stop()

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

    def test_bplatz_registration_uses_dedicated_persistence_and_never_shared_fallback(self):
        from types import SimpleNamespace

        with self.sessions() as session, session.begin():
            store = Store(
                name="Bplatz", slug="bplatz", domain="bplatz.de",
                country="DE", currency="EUR", status="active",
            )
            session.add(store)
            session.flush()
            connector = SimpleNamespace(
                store_key="bplatz",
                parse_raw=lambda raw: {
                    "raw_name": "Dior Sauvage Eau de Parfum 100 ml",
                    "brand_raw": "Dior",
                    "currency": "EUR",
                    "currency_explicit": True,
                    "product_url": "https://www.bplatz.de/product/1",
                    "raw_payload": dict(raw),
                },
            )
            expected = SimpleNamespace(
                status="promoted", offer_id=uuid4(),
                product_variant_id=uuid4(), reason=None,
            )
            with patch(
                "app.offers.bplatz_adapter.persist_bplatz_record",
                return_value=expected,
            ) as dedicated, patch.object(
                legacy_runtime, "persist_connector_record",
            ) as shared:
                result = legacy_runtime._persist_record_for_store(
                    session, store=store, connector=connector,
                    raw_record={"sku": "BPL-001"}, matcher=object(),
                )
            self.assertIs(result, expected)
            dedicated.assert_called_once()
            self.assertEqual(
                dedicated.call_args.kwargs["raw_record"]["raw_name"],
                "Dior Sauvage Eau de Parfum 100 ml",
            )
            self.assertEqual(
                dedicated.call_args.kwargs["raw_record"]["raw_payload"],
                {"sku": "BPL-001"},
            )
            shared.assert_not_called()

    def test_deloox_registration_uses_shared_persistence(self):
        from types import SimpleNamespace

        expected = ConnectorIngestionResult(
            ingestion_raw_id=uuid4(), status="promoted",
        )
        with self.sessions() as session, session.begin():
            store = session.get(Store, self.store_id)
            with patch.object(
                legacy_runtime, "persist_connector_record",
                return_value=expected,
            ) as shared:
                result = legacy_runtime._persist_record_for_store(
                    session, store=store,
                    connector=SimpleNamespace(store_key="deloox"),
                    raw_record={"sku": "DLX-001"}, matcher=object(),
                )
            self.assertIs(result, expected)
            shared.assert_called_once()


if __name__ == "__main__":
    unittest.main()
