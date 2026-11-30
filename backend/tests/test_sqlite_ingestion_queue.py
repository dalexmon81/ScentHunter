from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.workers import sqlite_queue
from app.workers.queueing import enqueue_offer_refresh


class SQLiteQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "queue.sqlite3")
        self.env = patch.dict(os.environ, {"SCENTHUNTER_SQLITE_QUEUE_DB": self.path})
        self.env.start()
        sqlite_queue.ensure_schema()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_enqueue_is_durable_and_claimable(self):
        job_id = sqlite_queue.enqueue("fetch", {"store_id": "store-1", "external_product_id": "p-1"})
        claimed = sqlite_queue.claim_next("worker-a")
        self.assertEqual(claimed["id"], job_id)
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["payload"]["external_product_id"], "p-1")
        sqlite_queue.finish(job_id)
        with sqlite_queue.connect() as conn:
            row = conn.execute("SELECT status FROM ingestion_queue_jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row["status"], "completed")

    def test_duplicate_active_payload_returns_existing_job(self):
        payload = {"store_id": "store-1", "external_product_id": "p-1"}
        first = sqlite_queue.enqueue("fetch", payload)
        second = sqlite_queue.enqueue("fetch", payload)
        self.assertEqual(first, second)

    def test_completed_payload_can_be_queued_again(self):
        payload = {"store_id": "store-1", "external_product_id": "p-1"}
        first = sqlite_queue.enqueue("fetch", payload)
        sqlite_queue.claim_next("worker-a")
        sqlite_queue.finish(first)
        second = sqlite_queue.enqueue("fetch", payload)
        self.assertNotEqual(first, second)

    def test_failure_retries_then_dead_letters(self):
        job_id = sqlite_queue.enqueue("fetch", {"external_product_id": "p-1"})
        job = sqlite_queue.claim_next("worker-a")
        self.assertEqual(sqlite_queue.fail_or_retry(job_id, job["attempts"], "temporary"), "queued")
        with sqlite_queue.connect() as conn:
            conn.execute("UPDATE ingestion_queue_jobs SET available_at=0 WHERE id=?", (job_id,))
        for attempt in range(2, sqlite_queue.MAX_ATTEMPTS + 1):
            with sqlite_queue.db_connection() as conn:
                conn.execute("UPDATE ingestion_queue_jobs SET available_at=0 WHERE id=?", (job_id,))
            job = sqlite_queue.claim_next("worker-a")
            self.assertEqual(job["attempts"], attempt)
            status = sqlite_queue.fail_or_retry(job_id, job["attempts"], "failure")
        self.assertEqual(status, "failed")

    def test_permanent_job_failure_skips_retry_backoff(self):
        job_id = sqlite_queue.enqueue("refresh", {"external_product_id": "missing"})
        job = sqlite_queue.claim_next("worker-a")
        self.assertEqual(
            sqlite_queue.fail_or_retry(
                job_id, job["attempts"], "ValueError: inactive store", retryable=False
            ),
            "failed",
        )
        with sqlite_queue.connect() as conn:
            row = conn.execute(
                "SELECT status, attempts FROM ingestion_queue_jobs WHERE id=?", (job_id,)
            ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 1)

    def test_offer_refresh_helper_queues_store_and_external_identity(self):
        with patch.dict(os.environ, {"SCENTHUNTER_QUEUE_BACKEND": "sqlite"}):
            job_id = enqueue_offer_refresh("store-1", "CJ-123")
        job = sqlite_queue.claim_next("worker-a")
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["stage"], "refresh")
        self.assertEqual(job["payload"], {"store_id": "store-1", "external_product_id": "CJ-123"})

    def test_daily_scheduler_enqueues_only_once_per_day(self):
        payload = {"store_id": "store-1", "cursor": None, "limit": 100}
        first = sqlite_queue.enqueue_daily_once("daily", "discover", payload, "2026-11-18")
        second = sqlite_queue.enqueue_daily_once("daily", "discover", payload, "2026-11-18")
        third = sqlite_queue.enqueue_daily_once("daily", "discover", payload, "2026-11-19")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertIsNotNone(third)

    def test_active_fetch_coalesces_same_dispatch_but_not_new_discovery_batch(self):
        base = {"store_id": "store-1", "external_product_id": "p-1"}
        first_payload = {**base, "event_idempotency_key": "event-a"}
        replay_payload = {**base, "event_idempotency_key": "event-a"}
        next_batch_payload = {**base, "event_idempotency_key": "event-b"}
        first = sqlite_queue.enqueue("fetch", first_payload)
        replay = sqlite_queue.enqueue("fetch", replay_payload)
        next_batch = sqlite_queue.enqueue("fetch", next_batch_payload)
        self.assertEqual(first, replay)
        self.assertNotEqual(first, next_batch)

    def test_existing_queue_rows_receive_dedupe_key_on_schema_upgrade(self):
        with sqlite_queue.db_connection() as conn:
            conn.execute("DROP INDEX IF EXISTS ix_ingestion_queue_stage_dedupe")
            conn.execute("DROP INDEX IF EXISTS ix_ingestion_queue_stale")
            conn.execute("ALTER TABLE ingestion_queue_jobs DROP COLUMN dedupe_key")
            conn.execute("ALTER TABLE ingestion_queue_jobs DROP COLUMN heartbeat_at")
            conn.execute(
                """INSERT INTO ingestion_queue_jobs
                   (id,stage,payload_json,status,attempts,available_at,created_at)
                   VALUES('legacy-row','fetch','{"external_product_id":"legacy"}',
                          'queued',0,0,0)"""
            )
            conn.execute(
                """INSERT INTO ingestion_queue_jobs
                   (id,stage,payload_json,status,attempts,available_at,created_at,started_at)
                   VALUES('legacy-running','fetch','{"external_product_id":"legacy-running"}',
                          'running',1,0,0,123.5)"""
            )
        sqlite_queue.ensure_schema()
        with sqlite_queue.connect() as conn:
            row = conn.execute(
                "SELECT dedupe_key FROM ingestion_queue_jobs WHERE id='legacy-row'"
            ).fetchone()
        self.assertTrue(row["dedupe_key"])
        with sqlite_queue.connect() as conn:
            running = conn.execute(
                "SELECT heartbeat_at FROM ingestion_queue_jobs WHERE id='legacy-running'"
            ).fetchone()
        self.assertEqual(running["heartbeat_at"], 123.5)


    def test_fetch_helper_carries_event_identity_and_discovery_helper_carries_batch(self):
        from app.workers.queueing import enqueue_discovery, enqueue_offer_fetch

        with patch.dict(os.environ, {"SCENTHUNTER_QUEUE_BACKEND": "sqlite"}):
            fetch_id = enqueue_offer_fetch(
                "store-1", "SKU-1", event_idempotency_key="stable-event-1"
            )
        fetch_job = sqlite_queue.claim_next("worker-a")
        self.assertEqual(fetch_job["id"], fetch_id)
        self.assertEqual(fetch_job["payload"]["event_idempotency_key"], "stable-event-1")
        sqlite_queue.finish(fetch_id)

        with patch.dict(os.environ, {"SCENTHUNTER_QUEUE_BACKEND": "sqlite"}):
            discovery_id = enqueue_discovery(
                "store-1", cursor="100", limit=100,
                discovery_batch_id="root-discovery-1",
            )
        discovery_job = sqlite_queue.claim_next("worker-a")
        self.assertEqual(discovery_job["id"], discovery_id)
        self.assertEqual(discovery_job["payload"]["discovery_batch_id"], "root-discovery-1")


    def test_completed_event_fetch_is_not_requeued_but_next_batch_is(self):
        first_payload = {
            "store_id": "store-1",
            "external_product_id": "p-1",
            "event_idempotency_key": "discovery-event-1",
        }
        first = sqlite_queue.enqueue("fetch", first_payload)
        claimed = sqlite_queue.claim_next("worker-a")
        self.assertEqual(claimed["id"], first)
        sqlite_queue.finish(first)

        replay = sqlite_queue.enqueue("fetch", first_payload)
        next_batch = sqlite_queue.enqueue(
            "fetch",
            {**first_payload, "event_idempotency_key": "discovery-event-2"},
        )
        self.assertEqual(replay, first)
        self.assertNotEqual(next_batch, first)

    def test_failed_event_fetch_can_be_reenqueued(self):
        payload = {
            "store_id": "store-1",
            "external_product_id": "p-1",
            "event_idempotency_key": "discovery-event-failed",
        }
        first = sqlite_queue.enqueue("fetch", payload)
        claimed = sqlite_queue.claim_next("worker-a")
        self.assertEqual(claimed["id"], first)
        self.assertEqual(
            sqlite_queue.fail_or_retry(first, claimed["attempts"], "terminal", retryable=False),
            "failed",
        )
        retry = sqlite_queue.enqueue("fetch", payload)
        self.assertNotEqual(retry, first)

    def test_concurrent_same_event_enqueue_returns_one_job(self):
        from concurrent.futures import ThreadPoolExecutor

        payload = {
            "store_id": "store-1",
            "external_product_id": "p-concurrent",
            "event_idempotency_key": "discovery-event-concurrent",
        }
        with ThreadPoolExecutor(max_workers=8) as executor:
            job_ids = list(executor.map(
                lambda _: sqlite_queue.enqueue("fetch", payload),
                range(16),
            ))
        self.assertEqual(len(set(job_ids)), 1)
        with sqlite_queue.connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM ingestion_queue_jobs "
                "WHERE stage='fetch' AND dedupe_key=?",
                (hashlib.sha256(
                    json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest(),),
            ).fetchone()["n"]
        self.assertEqual(count, 1)


    def test_stale_event_job_recovers_with_same_identity_and_attempts(self):
        import time

        payload = {
            "store_id": "store-1",
            "external_product_id": "p-stale",
            "event_idempotency_key": "discovery-event-stale",
        }
        job_id = sqlite_queue.enqueue("fetch", payload)
        claimed = sqlite_queue.claim_next("worker-crashed")
        self.assertEqual(claimed["id"], job_id)
        with sqlite_queue.db_connection() as conn:
            conn.execute(
                "UPDATE ingestion_queue_jobs SET heartbeat_at=? WHERE id=?",
                (time.time() - sqlite_queue.STALE_AFTER_SECONDS - 5, job_id),
            )

        self.assertEqual(sqlite_queue.recover_stale(), 1)
        replay = sqlite_queue.enqueue("fetch", payload)
        self.assertEqual(replay, job_id)
        recovered = sqlite_queue.claim_next("worker-recovery")
        self.assertEqual(recovered["id"], job_id)
        self.assertEqual(recovered["attempts"], 2)
        self.assertEqual(
            recovered["payload"]["event_idempotency_key"],
            "discovery-event-stale",
        )

    def test_stale_job_at_attempt_limit_dead_letters_and_allows_explicit_requeue(self):
        import time

        payload = {
            "store_id": "store-1",
            "external_product_id": "p-stale-limit",
            "event_idempotency_key": "discovery-event-stale-limit",
        }
        job_id = sqlite_queue.enqueue("fetch", payload)
        claimed = sqlite_queue.claim_next("worker-crashed")
        self.assertEqual(claimed["id"], job_id)
        with sqlite_queue.db_connection() as conn:
            conn.execute(
                "UPDATE ingestion_queue_jobs SET attempts=?, heartbeat_at=? WHERE id=?",
                (
                    sqlite_queue.MAX_ATTEMPTS,
                    time.time() - sqlite_queue.STALE_AFTER_SECONDS - 5,
                    job_id,
                ),
            )

        self.assertEqual(sqlite_queue.recover_stale(), 1)
        with sqlite_queue.connect() as conn:
            status = conn.execute(
                "SELECT status FROM ingestion_queue_jobs WHERE id=?", (job_id,)
            ).fetchone()["status"]
        self.assertEqual(status, "failed")
        replacement = sqlite_queue.enqueue("fetch", payload)
        self.assertNotEqual(replacement, job_id)


    def test_heartbeat_renews_lease_and_only_owner_can_complete(self):
        import time

        job_id = sqlite_queue.enqueue("fetch", {"store_id": "store-1", "external_product_id": "p-heartbeat"})
        claimed = sqlite_queue.claim_next("worker-owner")
        self.assertEqual(claimed["id"], job_id)
        old_started_at = claimed["started_at"]
        old_heartbeat_at = claimed["heartbeat_at"]
        with sqlite_queue.db_connection() as conn:
            conn.execute(
                "UPDATE ingestion_queue_jobs SET heartbeat_at=? WHERE id=?",
                (time.time() - 120, job_id),
            )

        self.assertFalse(sqlite_queue.heartbeat(job_id, "worker-other"))
        self.assertTrue(sqlite_queue.heartbeat(job_id, "worker-owner"))
        with sqlite_queue.connect() as conn:
            renewed = conn.execute(
                "SELECT started_at,heartbeat_at,worker_id,status FROM ingestion_queue_jobs WHERE id=?",
                (job_id,),
            ).fetchone()
        self.assertEqual(renewed["started_at"], old_started_at)
        self.assertGreater(renewed["heartbeat_at"], old_heartbeat_at)
        self.assertEqual(renewed["worker_id"], "worker-owner")
        self.assertEqual(renewed["status"], "running")
        self.assertEqual(sqlite_queue.recover_stale(), 0)
        self.assertFalse(sqlite_queue.finish(job_id, worker_id="worker-other"))
        self.assertTrue(sqlite_queue.finish(job_id, worker_id="worker-owner"))

    def test_old_worker_cannot_fail_job_after_ownership_changes(self):
        job_id = sqlite_queue.enqueue("fetch", {"store_id": "store-1", "external_product_id": "p-fence"})
        claimed = sqlite_queue.claim_next("worker-owner")
        self.assertEqual(claimed["id"], job_id)
        self.assertEqual(
            sqlite_queue.fail_or_retry(job_id, claimed["attempts"], "stale worker", worker_id="worker-other"),
            "lease_lost",
        )
        with sqlite_queue.connect() as conn:
            row = conn.execute(
                "SELECT status,worker_id FROM ingestion_queue_jobs WHERE id=?", (job_id,)
            ).fetchone()
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["worker_id"], "worker-owner")


if __name__ == "__main__":
    unittest.main()
