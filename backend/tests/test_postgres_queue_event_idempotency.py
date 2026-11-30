from __future__ import annotations

import os
import uuid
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
