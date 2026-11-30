from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.workers import postgres_queue as queue


pytestmark = pytest.mark.skipif(
    not os.environ.get("SCENTHUNTER_TEST_POSTGRES_URL"),
    reason="disposable PostgreSQL service is not configured",
)


def _mark_running(job_id: str) -> None:
    engine = queue.make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                queue._jobs.update()
                .where(queue._jobs.c.id == uuid.UUID(job_id))
                .values(status="running", attempts=1)
            )
    finally:
        engine.dispose()


def test_completed_event_replay_is_not_reenqueued_but_new_batch_is():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-completed",
    }
    first = queue.enqueue("fetch", payload)
    _mark_running(first)
    queue.finish(first)

    replay = queue.enqueue("fetch", payload)
    next_batch = queue.enqueue(
        "fetch", {**payload, "event_idempotency_key": "test-event-next-batch"}
    )

    assert replay == first
    assert next_batch != first


def test_failed_event_can_be_enqueued_again():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-failed",
    }
    first = queue.enqueue("fetch", payload)
    _mark_running(first)
    assert queue.fail_or_retry(first, 1, "terminal failure", retryable=False) == "failed"

    retry = queue.enqueue("fetch", payload)
    assert retry != first



def test_heartbeat_renews_lease_and_only_owner_can_complete():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-heartbeat",
    }
    job_id = queue.enqueue("fetch", payload)
    _mark_running(job_id)
    engine = queue.make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                queue._jobs.update()
                .where(queue._jobs.c.id == uuid.UUID(job_id))
                .values(
                    started_at=datetime.now(timezone.utc) - timedelta(seconds=120),
                    heartbeat_at=datetime.now(timezone.utc) - timedelta(seconds=120),
                    worker_id="heartbeat-owner",
                )
            )
    finally:
        engine.dispose()

    assert queue.heartbeat(job_id, "another-worker") is False
    assert queue.heartbeat(job_id, "heartbeat-owner") is True
    engine = queue.make_engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                select(
                    queue._jobs.c.started_at,
                    queue._jobs.c.heartbeat_at,
                    queue._jobs.c.worker_id,
                    queue._jobs.c.status,
                ).where(queue._jobs.c.id == uuid.UUID(job_id))
            ).one()
        assert row.worker_id == "heartbeat-owner"
        assert row.status == "running"
        assert row.started_at < datetime.now(timezone.utc) - timedelta(seconds=100)
        assert row.heartbeat_at > datetime.now(timezone.utc) - timedelta(seconds=30)
    finally:
        engine.dispose()

    assert queue.finish(job_id, worker_id="another-worker") is False
    assert queue.finish(job_id, worker_id="heartbeat-owner") is True


def test_old_postgres_worker_cannot_fail_job_after_ownership_changes():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-fence",
    }
    job_id = queue.enqueue("fetch", payload)
    _mark_running(job_id)
    engine = queue.make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                queue._jobs.update()
                .where(queue._jobs.c.id == uuid.UUID(job_id))
                .values(worker_id="current-owner")
            )
    finally:
        engine.dispose()

    assert queue.fail_or_retry(
        job_id, 1, "stale worker", worker_id="old-owner"
    ) == "lease_lost"
    engine = queue.make_engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                select(queue._jobs.c.status, queue._jobs.c.worker_id).where(
                    queue._jobs.c.id == uuid.UUID(job_id)
                )
            ).one()
        assert row.status == "running"
        assert row.worker_id == "current-owner"
    finally:
        engine.dispose()


def test_stale_event_job_recovers_same_id_and_can_be_reclaimed():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-stale-recovery",
    }
    job_id = queue.enqueue("fetch", payload)
    engine = queue.make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                queue._jobs.update()
                .where(queue._jobs.c.id == uuid.UUID(job_id))
                .values(
                    status="running",
                    attempts=1,
                    heartbeat_at=datetime.now(timezone.utc)
                    - timedelta(seconds=queue.STALE_AFTER_SECONDS + 5),
                    worker_id="crashed-worker",
                )
            )
    finally:
        engine.dispose()

    assert queue.recover_stale() == 1
    assert queue.enqueue("fetch", payload) == job_id

    engine = queue.make_engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                select(
                    queue._jobs.c.status,
                    queue._jobs.c.attempts,
                    queue._jobs.c.worker_id,
                ).where(queue._jobs.c.id == uuid.UUID(job_id))
            ).one()
        assert row.status == "queued"
        assert row.attempts == 1
        assert row.worker_id is None
    finally:
        engine.dispose()


def test_stale_event_at_attempt_limit_dead_letters_and_allows_requeue():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-stale-dead-letter",
    }
    job_id = queue.enqueue("fetch", payload)
    engine = queue.make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                queue._jobs.update()
                .where(queue._jobs.c.id == uuid.UUID(job_id))
                .values(
                    status="running",
                    attempts=queue.MAX_ATTEMPTS,
                    heartbeat_at=datetime.now(timezone.utc)
                    - timedelta(seconds=queue.STALE_AFTER_SECONDS + 5),
                    worker_id="crashed-worker",
                )
            )
    finally:
        engine.dispose()

    assert queue.recover_stale() == 1
    engine = queue.make_engine()
    try:
        with engine.connect() as connection:
            status = connection.execute(
                select(queue._jobs.c.status).where(
                    queue._jobs.c.id == uuid.UUID(job_id)
                )
            ).scalar_one()
        assert status == "failed"
    finally:
        engine.dispose()

    replacement = queue.enqueue("fetch", payload)
    assert replacement != job_id


def test_concurrent_same_event_enqueue_returns_one_job():
    payload = {
        "store_id": "test-store",
        "external_product_id": "test-product",
        "event_idempotency_key": "test-event-concurrent",
    }
    with ThreadPoolExecutor(max_workers=8) as executor:
        job_ids = list(executor.map(
            lambda _: queue.enqueue("fetch", payload),
            range(16),
        ))

    assert len(set(job_ids)) == 1
    engine = queue.make_engine()
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                select(queue._jobs.c.id).where(
                    queue._jobs.c.stage == "fetch",
                    queue._jobs.c.dedupe_key == queue._serialize(payload)[1],
                )
            ).all()
        assert len(rows) == 1
    finally:
        engine.dispose()
