from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, Store, IngestionRun, DiscoveryRun, ExtractionRun, StoreProduct
from app.repositories.ingestion_runs import (
    finish_discovery_run,
    finish_extraction_run,
    finish_ingestion_run,
    record_ingestion_progress,
    start_discovery_run,
    start_extraction_run,
    start_ingestion_run,
)


class IngestionRunLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = Store(
            name="Fixture Store",
            slug="fixture-store",
            currency="EUR",
            status="active",
        )
        self.session.add(self.store)
        self.session.flush()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_legacy_worker_import_is_same_implementation(self) -> None:
        from app.workers.ingestion_run import start_ingestion_run as legacy_start
        from app.repositories.ingestion_runs import start_ingestion_run as canonical_start
        self.assertIs(legacy_start, canonical_start)

    def test_run_tracks_progress_and_finishes(self) -> None:
        run_id = start_ingestion_run(self.session, store_id=self.store.id)
        record_ingestion_progress(
            self.session,
            run_id=run_id,
            products_discovered=12,
            offers_created=3,
            offers_updated=2,
            offers_rejected=1,
            error="one product could not be parsed",
        )
        finish_ingestion_run(self.session, run_id=run_id, status="partial")

        row = self.session.get(IngestionRun, run_id)
        self.assertEqual(row.status, "partial")
        self.assertIsNotNone(row.finished_at)
        self.assertEqual(row.products_discovered, 12)
        self.assertEqual(row.offers_created, 3)
        self.assertEqual(row.offers_updated, 2)
        self.assertEqual(row.offers_rejected, 1)
        self.assertEqual(row.errors, ["one product could not be parsed"])

    def test_queue_job_attempts_are_distinct_and_idempotently_identified(self) -> None:
        first_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="queue-job-123", attempt_number=1,
        )
        retry_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="queue-job-123", attempt_number=2,
        )
        first = self.session.get(IngestionRun, first_id)
        retry = self.session.get(IngestionRun, retry_id)
        self.assertNotEqual(first.id, retry.id)
        self.assertEqual((first.job_id, first.attempt_number), ("queue-job-123", 1))
        self.assertEqual((retry.job_id, retry.attempt_number), ("queue-job-123", 2))

        with self.assertRaises(IntegrityError):
            with self.session.begin_nested():
                start_ingestion_run(
                    self.session, store_id=self.store.id,
                    job_id="queue-job-123", attempt_number=2,
                )

    def test_celery_redelivery_allocates_new_attempt_after_committed_running_run(self) -> None:
        first_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="celery-redelivery-123", allocate_attempt=True,
        )
        self.session.commit()  # Simulate the run row committed before worker loss.
        second_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="celery-redelivery-123", allocate_attempt=True,
        )
        self.session.commit()
        first = self.session.get(IngestionRun, first_id)
        second = self.session.get(IngestionRun, second_id)
        self.assertEqual(first.status, "running")
        self.assertEqual(second.status, "running")
        self.assertEqual((first.job_id, first.attempt_number), ("celery-redelivery-123", 1))
        self.assertEqual((second.job_id, second.attempt_number), ("celery-redelivery-123", 2))

    def test_concurrent_celery_deliveries_receive_distinct_attempt_numbers(self) -> None:
        with TemporaryDirectory() as directory:
            engine = create_engine(
                f"sqlite:///{directory}/attempts.db",
                connect_args={"timeout": 30},
            )
            Base.metadata.create_all(engine)
            with Session(engine) as setup:
                store = Store(
                    name="Concurrent Fixture",
                    slug="concurrent-fixture",
                    currency="EUR",
                    status="active",
                )
                setup.add(store)
                setup.commit()
                store_id = store.id

            def allocate():
                with Session(engine) as session, session.begin():
                    return start_ingestion_run(
                        session, store_id=store_id,
                        job_id="celery-concurrent-123", allocate_attempt=True,
                    )

            with ThreadPoolExecutor(max_workers=2) as pool:
                run_ids = list(pool.map(lambda _: allocate(), range(2)))
            with Session(engine) as session:
                attempts = {
                    session.get(IngestionRun, run_id).attempt_number
                    for run_id in run_ids
                }
            engine.dispose()
        self.assertEqual(attempts, {1, 2})

    def test_celery_attempt_allocator_advances_after_terminal_attempt(self) -> None:
        first_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="celery-terminal-123", allocate_attempt=True,
        )
        finish_ingestion_run(self.session, run_id=first_id, status="failed")
        second_id = start_ingestion_run(
            self.session, store_id=self.store.id,
            job_id="celery-terminal-123", allocate_attempt=True,
        )
        first = self.session.get(IngestionRun, first_id)
        second = self.session.get(IngestionRun, second_id)
        self.assertEqual(first.status, "failed")
        self.assertEqual((first.attempt_number, second.attempt_number), (1, 2))

    def test_attempt_metadata_requires_a_complete_valid_pair(self) -> None:
        for kwargs in (
            {"attempt_number": 1},
            {"job_id": "job-zero", "attempt_number": 0},
            {"job_id": "job-bool", "attempt_number": True},
            {"job_id": "   ", "attempt_number": 1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    start_ingestion_run(self.session, store_id=self.store.id, **kwargs)

    def test_manual_run_remains_compatible_without_job_metadata(self) -> None:
        run_id = start_ingestion_run(self.session, store_id=self.store.id)
        row = self.session.get(IngestionRun, run_id)
        self.assertIsNone(row.job_id)
        self.assertIsNone(row.attempt_number)

    def test_worker_dispatch_forwards_job_and_attempt_identity(self) -> None:
        from app.workers.tasks import _execute

        handler = Mock(return_value={"status": "ok"})
        with patch("app.workers.runtime.get_handler", return_value=handler):
            result = _execute(
                "fetch", {"store_id": "fixture"},
                job_id="queue-job-456", attempt_number=3,
            )
        self.assertEqual(result, {"status": "ok"})
        handler.assert_called_once_with(
            {"store_id": "fixture"},
            job_id="queue-job-456", attempt_number=3,
        )

    def test_unknown_store_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown store_id"):
            start_ingestion_run(self.session, store_id=uuid4())

    def test_negative_or_boolean_counter_is_rejected(self) -> None:
        run_id = start_ingestion_run(self.session, store_id=self.store.id)
        for value in (-1, True, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    record_ingestion_progress(
                        self.session, run_id=run_id, products_discovered=value
                    )

    def test_terminal_run_cannot_be_updated_or_finished_twice(self) -> None:
        run_id = start_ingestion_run(self.session, store_id=self.store.id)
        finish_ingestion_run(self.session, run_id=run_id)
        with self.assertRaisesRegex(ValueError, "cannot update"):
            record_ingestion_progress(
                self.session, run_id=run_id, products_discovered=1
            )
        with self.assertRaisesRegex(ValueError, "cannot finish"):
            finish_ingestion_run(self.session, run_id=run_id)

    def test_errors_are_bounded_to_latest_one_hundred(self) -> None:
        run_id = start_ingestion_run(self.session, store_id=self.store.id)
        for index in range(105):
            record_ingestion_progress(
                self.session, run_id=run_id, error=f"error-{index}"
            )
        row = self.session.get(IngestionRun, run_id)
        self.assertEqual(len(row.errors), 100)
        self.assertEqual(row.errors[0], "error-5")
        self.assertEqual(row.errors[-1], "error-104")


    def test_discovery_run_records_page_counts_and_parent_ingestion(self):
        ingestion_id = start_ingestion_run(self.session, store_id=self.store.id)
        discovery_id = start_discovery_run(
            self.session, store_id=self.store.id,
            ingestion_run_id=ingestion_id, discovery_method="fixture_connector",
        )
        finish_discovery_run(
            self.session, run_id=discovery_id, status="partial",
            pages_scanned=1, products_seen=5, products_new=3,
            products_existing=2, error="one enqueue failed",
        )
        row = self.session.get(DiscoveryRun, discovery_id)
        self.assertEqual(row.ingestion_run_id, ingestion_id)
        self.assertEqual(row.status, "partial")
        self.assertEqual(row.pages_scanned, 1)
        self.assertEqual(row.products_seen, 5)
        self.assertEqual(row.products_new, 3)
        self.assertEqual(row.products_existing, 2)
        self.assertEqual(row.errors, ["one enqueue failed"])
        self.assertIsNotNone(row.finished_at)

    def test_discovery_run_rejects_parent_from_another_store(self):
        other_store = Store(name="Other", slug="other", currency="EUR", status="active")
        self.session.add(other_store)
        self.session.flush()
        parent_id = start_ingestion_run(self.session, store_id=other_store.id)
        with self.assertRaisesRegex(ValueError, "does not belong to store"):
            start_discovery_run(
                self.session, store_id=self.store.id,
                ingestion_run_id=parent_id, discovery_method="fixture",
            )

    def test_extraction_run_records_hash_and_bounded_fields(self):
        product = StoreProduct(
            store_id=self.store.id, external_product_id="SKU-1",
            canonical_url="https://shop.example/product/1",
        )
        self.session.add(product)
        self.session.flush()
        parent_id = start_ingestion_run(self.session, store_id=self.store.id)
        extraction_id = start_extraction_run(
            self.session, store_id=self.store.id, ingestion_run_id=parent_id,
            store_product_id=product.id, requested_url=product.canonical_url,
            parser_version="fixture-v1",
        )
        digest = "a" * 64
        finish_extraction_run(
            self.session, run_id=extraction_id, status="completed",
            http_status=200, response_sha256=digest,
            extracted_fields={"title": "Example", "size_ml": 100},
        )
        row = self.session.get(ExtractionRun, extraction_id)
        self.assertEqual(row.status, "completed")
        self.assertEqual(row.http_status, 200)
        self.assertEqual(row.response_sha256, digest)
        self.assertEqual(row.parser_version, "fixture-v1")
        self.assertEqual(row.extracted_fields, {"title": "Example", "size_ml": 100})
        self.assertIsNotNone(row.finished_at)

    def test_extraction_run_rejects_non_http_locator_and_foreign_store_product(self):
        with self.assertRaisesRegex(ValueError, "absolute HTTP"):
            start_extraction_run(
                self.session, store_id=self.store.id, requested_url="SKU-1",
            )
        other_store = Store(
            name="Other", slug="other-store", currency="EUR", status="active",
        )
        self.session.add(other_store)
        self.session.flush()
        product = StoreProduct(
            store_id=other_store.id, external_product_id="OTHER-1",
            canonical_url="https://other.example/product/1",
        )
        self.session.add(product)
        self.session.flush()
        with self.assertRaisesRegex(ValueError, "does not belong to store"):
            start_extraction_run(
                self.session, store_id=self.store.id,
                requested_url=product.canonical_url, store_product_id=product.id,
            )


if __name__ == "__main__":
    unittest.main()
