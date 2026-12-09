"""Regression test: aged refresh jobs must not starve behind discovery.

2026-12-06 -> 2026-12-09 the single-threaded worker claimed discovery jobs
for three days while 57 refresh jobs sat queued with attempts=0: strict
discover-first priority plus self-replenishing discovery pages (each full
page enqueues the next one, see app/discovery/dispatch.py) meant refresh
never got a turn. Refresh jobs older than REFRESH_STARVATION_AFTER_SECONDS
must therefore jump the queue, while fresh refresh jobs keep their normal
turn after discovery.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    JSON,
    MetaData,
    String,
    Table,
    Text,
    Uuid,
    create_engine,
    insert,
)

from app.workers import postgres_queue as queue


def test_claim_next_claims_aged_refresh_before_new_discovery(monkeypatch):
    engine = create_engine(os.environ["SCENTHUNTER_TEST_POSTGRES_URL"])
    metadata = MetaData()
    jobs = Table(
        "test_refresh_starvation_jobs",
        metadata,
        Column("id", Uuid(as_uuid=True), primary_key=True),
        Column("stage", String(24), nullable=False),
        Column("payload", JSON, nullable=False),
        Column("dedupe_key", String(64), nullable=False),
        Column("status", String(16), nullable=False),
        Column("attempts", Integer, nullable=False),
        Column("max_attempts", Integer, nullable=False),
        Column("available_at", DateTime(timezone=True), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("started_at", DateTime(timezone=True)),
        Column("finished_at", DateTime(timezone=True)),
        Column("worker_id", String(200)),
        Column("last_error", Text),
    )
    schedule = Table(
        "test_refresh_starvation_schedule",
        metadata,
        Column("schedule_key", String(200), primary_key=True),
        Column("scheduled_day", String(10), nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
    )
    metadata.create_all(engine)
    try:
        now = datetime.now(timezone.utc)
        aged_refresh_id, discover_id, fresh_refresh_id = [
            uuid.uuid4() for _ in range(3)
        ]
        with engine.begin() as connection:
            connection.execute(
                insert(jobs),
                [
                    {
                        "id": discover_id,
                        "stage": "discover",
                        "payload": {"store_id": "deloox-be"},
                        "dedupe_key": "d1",
                        "status": "queued",
                        "attempts": 0,
                        "max_attempts": 5,
                        "available_at": now - timedelta(hours=2),
                        "created_at": now - timedelta(hours=2),
                    },
                    {
                        "id": aged_refresh_id,
                        "stage": "refresh",
                        "payload": {"store_id": "sabina-es"},
                        "dedupe_key": "r-old",
                        "status": "queued",
                        "attempts": 0,
                        "max_attempts": 5,
                        "available_at": now - timedelta(hours=2),
                        "created_at": now - timedelta(hours=2),
                    },
                    {
                        "id": fresh_refresh_id,
                        "stage": "refresh",
                        "payload": {"store_id": "parfumzentrum-de"},
                        "dedupe_key": "r-new",
                        "status": "queued",
                        "attempts": 0,
                        "max_attempts": 5,
                        "available_at": now - timedelta(minutes=10),
                        "created_at": now - timedelta(minutes=10),
                    },
                ],
            )

        monkeypatch.delenv("SCENTHUNTER_QUEUE_MIN_CREATED_AT", raising=False)
        monkeypatch.setattr(queue, "_jobs", jobs)
        monkeypatch.setattr(queue, "_schedule", schedule)
        monkeypatch.setattr(queue, "make_engine", lambda: engine)
        monkeypatch.setattr(queue, "_require_postgresql", lambda: None)

        first = queue.claim_next("starvation-test-worker")
        second = queue.claim_next("starvation-test-worker")
        third = queue.claim_next("starvation-test-worker")

        assert first is not None and first["id"] == aged_refresh_id
        assert second is not None and second["id"] == discover_id
        assert third is not None and third["id"] == fresh_refresh_id
    finally:
        metadata.drop_all(engine)
        engine.dispose()
