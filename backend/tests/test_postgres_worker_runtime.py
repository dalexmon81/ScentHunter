from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, delete, select

from app.workers import postgres_queue
from app.workers.postgres_queue import _jobs, enqueue
from app.workers.postgres_worker import process_next_job
from app.workers.runtime import get_handler, register_handler


DATABASE_URL = os.environ.get("SCENTHUNTER_TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="requires disposable PostgreSQL service",
)


class PostgresWorkerRuntimeTests:
    def setup_method(self):
        self.engine = create_engine(DATABASE_URL, pool_pre_ping=True)
        with self.engine.begin() as connection:
            connection.execute(delete(_jobs))
        self.previous_handler = get_handler("discover")

    def teardown_method(self):
        if self.previous_handler is not None:
            register_handler("discover", self.previous_handler)
        with self.engine.begin() as connection:
            connection.execute(delete(_jobs))
        self.engine.dispose()

    def state(self, job_id):
        with self.engine.connect() as connection:
            return connection.execute(
                select(_jobs).where(_jobs.c.id == UUID(str(job_id)))
            ).mappings().one()

    def test_production_worker_claims_executes_and_completes_postgres_job(self):
        payload = {"test_run": str(uuid4()), "purpose": "worker-runtime-smoke"}
        seen = []

        def handler(received):
            seen.append(received)
            return {"accepted": received["purpose"]}

        register_handler("discover", handler)
        job_id = enqueue("discover", payload)

        outcome = process_next_job("ci-postgres-worker")

        row = self.state(job_id)
        assert outcome == "completed"
        assert seen == [payload]
        assert row["status"] == "completed"
        assert row["attempts"] == 1
        assert row["worker_id"] is None
        assert row["finished_at"] is not None

    def test_transient_handler_failure_is_requeued_by_production_worker(self):
        payload = {"test_run": str(uuid4()), "purpose": "retry-smoke"}

        def handler(_received):
            raise RuntimeError("temporary test failure")

        register_handler("discover", handler)
        job_id = enqueue("discover", payload)

        outcome = process_next_job("ci-postgres-worker")
        row = self.state(job_id)

        assert outcome == "queued"
        assert row["status"] == "queued"
        assert row["attempts"] == 1
        assert "temporary test failure" in row["last_error"]
        assert row["available_at"] is not None

    def test_non_retryable_handler_failure_is_terminal(self):
        payload = {"test_run": str(uuid4()), "purpose": "terminal-smoke"}

        def handler(_received):
            raise ValueError("invalid test payload")

        register_handler("discover", handler)
        job_id = enqueue("discover", payload)

        outcome = process_next_job("ci-postgres-worker")
        row = self.state(job_id)

        assert outcome == "failed"
        assert row["status"] == "failed"
        assert row["attempts"] == 1
        assert "invalid test payload" in row["last_error"]

    def test_worker_reports_idle_when_no_postgres_job_is_ready(self):
        assert process_next_job("ci-postgres-worker") == "idle"
