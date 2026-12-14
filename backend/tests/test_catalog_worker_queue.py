from __future__ import annotations
import os
import unittest
from unittest.mock import patch
from app.connectors.base import ConnectorUnavailable
from app.workers.celery_app import TASK_ROUTES, celery_app, queue_is_configured, require_worker_broker
from app.workers.queueing import enqueue_discovery
from app.workers.runtime import clear_handlers, register_handler
from app.workers.tasks import HandlerNotConfigured, RetryableCatalogTask, _execute

class CatalogWorkerQueueTests(unittest.TestCase):
    def tearDown(self):
        clear_handlers()

    def test_only_implemented_runtime_stages_have_routes(self):
        expected = {
            "app.workers.tasks.discover_store_products": "discovery",
            "app.workers.tasks.fetch_store_offers": "offers",
            "app.workers.tasks.refresh_price_and_stock": "refresh",
        }
        self.assertEqual({name: route["queue"] for name, route in TASK_ROUTES.items()}, expected)
        self.assertEqual({queue.name for queue in celery_app.conf.task_queues}, {"discovery", "offers", "refresh"})

    def test_unimplemented_pipeline_stages_are_not_registerable(self):
        for stage in ("normalize", "match", "validate", "quarantine", "reprocess"):
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                register_handler(stage, lambda payload: None)

    def test_delivery_and_retry_safety_defaults(self):
        self.assertTrue(celery_app.conf.task_acks_late)
        self.assertTrue(celery_app.conf.task_reject_on_worker_lost)
        self.assertEqual(celery_app.conf.worker_prefetch_multiplier, 1)
        self.assertEqual(celery_app.conf.task_default_delivery_mode, "persistent")
        self.assertEqual(celery_app.conf.task_annotations["*"]["max_retries"], 5)

    def test_transient_connector_outage_is_retryable(self):
        self.assertIn(ConnectorUnavailable, RetryableCatalogTask.autoretry_for)
        self.assertIn(TimeoutError, RetryableCatalogTask.autoretry_for)
        self.assertIn(ConnectionError, RetryableCatalogTask.autoretry_for)

    def test_worker_startup_requires_explicit_broker(self):
        with self.assertRaisesRegex(RuntimeError, "SCENTHUNTER_REDIS_URL"):
            require_worker_broker({})
        self.assertEqual(require_worker_broker({"SCENTHUNTER_REDIS_URL": "rediss://redis.example/0"}), "rediss://redis.example/0")

    def test_postgres_daily_dedupe_key_changes_by_day_but_is_stable_within_day(self):
        from app.workers.postgres_queue import _daily_dedupe_key

        first = _daily_dedupe_key("payload-hash", "schedule:deloox-be:daily-discovery", "2026-11-24")
        repeated = _daily_dedupe_key("payload-hash", "schedule:deloox-be:daily-discovery", "2026-11-24")
        next_day = _daily_dedupe_key("payload-hash", "schedule:deloox-be:daily-discovery", "2026-11-25")
        other_schedule = _daily_dedupe_key("payload-hash", "schedule:sabina-es:daily-discovery", "2026-11-24")

        self.assertEqual(first, repeated)
        self.assertNotEqual(first, next_day)
        self.assertNotEqual(first, other_schedule)
        self.assertEqual(len(first), 64)

    def test_queue_always_routes_to_postgres(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {"SCENTHUNTER_QUEUE_BACKEND": "postgres"}, clear=True):
            with patch("app.workers.postgres_queue.enqueue", return_value="job-123") as enqueue:
                self.assertEqual(enqueue_discovery("store-1"), "job-123")
                enqueue.assert_called_once_with("discover", {
                    "store_id": "store-1", "cursor": None, "limit": 100
                })

    def test_discovery_page_limit_is_bounded(self):
        with self.assertRaises(ValueError):
            enqueue_discovery("store-1", limit=1001)

    def test_handler_registry_requires_explicit_registration(self):
        with self.assertRaises(HandlerNotConfigured):
            _execute("discover", {"store_id": "store-1"})
        register_handler("discover", lambda payload: {"accepted": payload["store_id"]})
        self.assertEqual(_execute("discover", {"store_id": "store-1"}), {"accepted": "store-1"})

    def test_unknown_stages_are_rejected(self):
        with self.assertRaises(ValueError):
            register_handler("unknown", lambda payload: None)


class RefreshFairnessTests(unittest.TestCase):
    """claim_next must not let self-seeding discovery starve refresh forever.

    After REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS consecutive discover claims
    the oldest queued refresh gets its turn (see postgres_queue.py).
    """

    def test_refresh_turn_due_after_five_consecutive_discover_claims(self):
        from app.workers.postgres_queue import (
            REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS,
            _refresh_turn_due,
        )

        self.assertEqual(REFRESH_FAIRNESS_AFTER_DISCOVER_CLAIMS, 5)
        for streak in range(5):
            self.assertFalse(_refresh_turn_due(streak), f"streak={streak}")
        self.assertTrue(_refresh_turn_due(5))
        self.assertTrue(_refresh_turn_due(6))

    def test_discover_claim_extends_streak_and_other_stages_reset_it(self):
        from app.workers.postgres_queue import _next_discover_streak

        self.assertEqual(_next_discover_streak("discover", 0), 1)
        self.assertEqual(_next_discover_streak("discover", 4), 5)
        self.assertEqual(_next_discover_streak("refresh", 5), 0)
        self.assertEqual(_next_discover_streak("fetch", 5), 0)

    def test_stage_priority_prefers_discover_normally_and_refresh_when_due(self):
        from sqlalchemy.dialects import postgresql

        from app.workers.postgres_queue import _stage_priority

        normal = _stage_priority(False).compile(dialect=postgresql.dialect()).params
        self.assertEqual(normal["stage_1"], "discover")
        self.assertEqual(normal["param_1"], 0)
        self.assertEqual(normal["stage_2"], "refresh")
        self.assertEqual(normal["param_2"], 1)

        due = _stage_priority(True).compile(dialect=postgresql.dialect()).params
        self.assertEqual(due["stage_1"], "refresh")
        self.assertEqual(due["param_1"], 0)
        self.assertEqual(due["stage_2"], "discover")
        self.assertEqual(due["param_2"], 1)


class FetchFairnessTests(unittest.TestCase):
    """claim_next must not let discover (and refresh) starve fetch forever.

    Fetch is priority 2, below discover and refresh, so while the discover
    queue never empties -- and refresh keeps getting its own fair turns --
    a fetch job is never claimed. After
    FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS consecutive non-fetch claims the
    oldest queued fetch gets its turn (see postgres_queue.py).
    """

    def test_fetch_turn_due_after_five_consecutive_non_fetch_claims(self):
        from app.workers.postgres_queue import (
            FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS,
            _fetch_turn_due,
        )

        self.assertEqual(FETCH_FAIRNESS_AFTER_NON_FETCH_CLAIMS, 5)
        for streak in range(5):
            self.assertFalse(_fetch_turn_due(streak), f"streak={streak}")
        self.assertTrue(_fetch_turn_due(5))
        self.assertTrue(_fetch_turn_due(6))

    def test_non_fetch_streak_advances_on_discover_and_refresh_and_resets_on_fetch(self):
        from app.workers.postgres_queue import _next_non_fetch_streak

        self.assertEqual(_next_non_fetch_streak("discover", 0), 1)
        self.assertEqual(_next_non_fetch_streak("discover", 4), 5)
        # A refresh claim does NOT reset this streak: refresh already gets
        # its own fair turns, and resetting here would keep the fetch
        # streak below its threshold forever.
        self.assertEqual(_next_non_fetch_streak("refresh", 4), 5)
        self.assertEqual(_next_non_fetch_streak("fetch", 5), 0)

    def test_stage_priority_prefers_fetch_when_due_and_refresh_when_both_due(self):
        from sqlalchemy.dialects import postgresql

        from app.workers.postgres_queue import _stage_priority

        fetch_due = _stage_priority(False, True).compile(dialect=postgresql.dialect()).params
        self.assertEqual(fetch_due["stage_1"], "fetch")
        self.assertEqual(fetch_due["param_1"], 0)
        self.assertEqual(fetch_due["stage_2"], "refresh")
        self.assertEqual(fetch_due["param_2"], 1)

        both_due = _stage_priority(True, True).compile(dialect=postgresql.dialect()).params
        self.assertEqual(both_due["stage_1"], "refresh")
        self.assertEqual(both_due["param_1"], 0)
        self.assertEqual(both_due["stage_2"], "fetch")
        self.assertEqual(both_due["param_2"], 1)

        normal = _stage_priority(False, False).compile(dialect=postgresql.dialect()).params
        self.assertEqual(normal["stage_1"], "discover")
        self.assertEqual(normal["param_1"], 0)
        self.assertEqual(normal["stage_2"], "refresh")
        self.assertEqual(normal["param_2"], 1)

class InactiveStoreSkipTests(unittest.TestCase):
    """claim_next must not spend a worker turn on a job whose store is not active.

    Diagnosis run #15: the fetch queue head is dominated by quarantined
    stores (notino-fr 82 jobs, bplatz 51) and every fetch turn was wasted
    on a job failing terminally at the first attempt, because every stage
    handler raises before doing any work when the store is not active
    (see postgres_queue._active_store_condition).
    """

    def test_known_store_statuses(self):
        from app.workers.postgres_queue import _store_status_claimable

        self.assertTrue(_store_status_claimable("active"))
        # Unknown store (no row / no store_id): claimable, fail closed.
        self.assertTrue(_store_status_claimable(None))
        for status in ("quarantined", "inactive", "paused"):
            with self.subTest(status=status):
                self.assertFalse(_store_status_claimable(status))

    def test_condition_sql_keeps_unknown_store_and_requires_active(self):
        from sqlalchemy.dialects import postgresql

        from app.workers.postgres_queue import _active_store_condition, _stores

        store = _stores.alias("queue_claim_store")
        compiled = _active_store_condition(store).compile(dialect=postgresql.dialect())
        self.assertIn("IS NULL", str(compiled))
        self.assertIn("active", list(compiled.params.values()))


if __name__ == "__main__":
    unittest.main()
