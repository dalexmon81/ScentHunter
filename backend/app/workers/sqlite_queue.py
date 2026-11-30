"""Durable single-machine SQLite queue for the isolated Fly pilot."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

DEFAULT_DB = "/data/catalog/ingestion_queue.sqlite3"
MAX_ATTEMPTS = 5
STALE_AFTER_SECONDS = 900


def database_path() -> Path:
    return Path(os.environ.get("SCENTHUNTER_SQLITE_QUEUE_DB", DEFAULT_DB)).expanduser().resolve()


def connect() -> sqlite3.Connection:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def db_connection() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def ensure_schema() -> None:
    with db_connection() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS ingestion_queue_jobs (
            id TEXT PRIMARY KEY,
            stage TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            dedupe_key TEXT,
            status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            available_at REAL NOT NULL,
            created_at REAL NOT NULL,
            started_at REAL,
            heartbeat_at REAL,
            finished_at REAL,
            worker_id TEXT,
            last_error TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_ingestion_queue_ready
            ON ingestion_queue_jobs(status, available_at, created_at);
        CREATE INDEX IF NOT EXISTS ix_ingestion_queue_stale
            ON ingestion_queue_jobs(status, started_at);
        CREATE TABLE IF NOT EXISTS ingestion_queue_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(ingestion_queue_jobs)").fetchall()}
        if "dedupe_key" not in columns:
            conn.execute("ALTER TABLE ingestion_queue_jobs ADD COLUMN dedupe_key TEXT")
        if "heartbeat_at" not in columns:
            conn.execute("ALTER TABLE ingestion_queue_jobs ADD COLUMN heartbeat_at REAL")
        conn.execute(
            "UPDATE ingestion_queue_jobs SET heartbeat_at=started_at "
            "WHERE status='running' AND heartbeat_at IS NULL"
        )
        rows = conn.execute("SELECT id, payload_json FROM ingestion_queue_jobs WHERE dedupe_key IS NULL").fetchall()
        for row in rows:
            payload = json.loads(row["payload_json"])
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            conn.execute("UPDATE ingestion_queue_jobs SET dedupe_key=? WHERE id=?", (hashlib.sha256(encoded.encode("utf-8")).hexdigest(), row["id"]))
        conn.execute("CREATE INDEX IF NOT EXISTS ix_ingestion_queue_stage_dedupe ON ingestion_queue_jobs(stage, dedupe_key, status)")
        conn.execute("DROP INDEX IF EXISTS ix_ingestion_queue_stale")
        conn.execute("CREATE INDEX ix_ingestion_queue_stale ON ingestion_queue_jobs(status, heartbeat_at)")


def enqueue(stage: str, payload: Mapping[str, Any]) -> str:
    if not stage or not isinstance(payload, Mapping):
        raise ValueError("stage and JSON-object payload are required")
    ensure_schema()
    now = time.time()
    job_id = uuid.uuid4().hex
    payload_json = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    dedupe_json = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    dedupe_key = hashlib.sha256(dedupe_json.encode("utf-8")).hexdigest()
    with db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if payload.get("event_idempotency_key"):
            existing = conn.execute(
                """SELECT id FROM ingestion_queue_jobs
                   WHERE stage=? AND status IN ('queued','running','completed') AND dedupe_key=?
                   ORDER BY created_at LIMIT 1""",
                (stage, dedupe_key),
            ).fetchone()
        else:
            existing = conn.execute(
                """SELECT id FROM ingestion_queue_jobs
                   WHERE stage=? AND status IN ('queued','running') AND dedupe_key=?
                   ORDER BY created_at LIMIT 1""",
                (stage, dedupe_key),
            ).fetchone()
        if existing:
            return str(existing["id"])
        conn.execute(
            """INSERT INTO ingestion_queue_jobs
               (id,stage,payload_json,dedupe_key,status,attempts,available_at,created_at)
               VALUES(?,?,?,?, 'queued',0,?,?)""",
            (job_id, stage, payload_json, dedupe_key, now, now),
        )
    return job_id


def enqueue_daily_once(schedule_key: str, stage: str, payload: Mapping[str, Any], day: str) -> str | None:
    """Atomically enqueue one scheduled job per UTC day."""
    ensure_schema()
    now = time.time()
    job_id = uuid.uuid4().hex
    payload_json = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT value FROM ingestion_queue_meta WHERE key=?", (schedule_key,)
        ).fetchone()
        if row and row["value"] == day:
            return None
        conn.execute(
            """INSERT INTO ingestion_queue_jobs
               (id,stage,payload_json,status,attempts,available_at,created_at)
               VALUES(?,?,?,'queued',0,?,?)""",
            (job_id, stage, payload_json, now, now),
        )
        conn.execute(
            """INSERT INTO ingestion_queue_meta(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (schedule_key, day),
        )
    return job_id


def claim_next(worker_id: str) -> dict[str, Any] | None:
    ensure_schema()
    now = time.time()
    with db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM ingestion_queue_jobs
               WHERE status='queued' AND available_at<=?
               ORDER BY created_at,id LIMIT 1""",
            (now,),
        ).fetchone()
        if row is None:
            return None
        cur = conn.execute(
            """UPDATE ingestion_queue_jobs
               SET status='running', attempts=attempts+1, started_at=?, heartbeat_at=?, worker_id=?,
                   finished_at=NULL, last_error=NULL
               WHERE id=? AND status='queued'""",
            (now, now, worker_id, row["id"]),
        )
        if cur.rowcount != 1:
            return None
        result = dict(row)
        result.update(status="running", attempts=int(row["attempts"]) + 1, started_at=now, heartbeat_at=now, worker_id=worker_id)
        result["payload"] = json.loads(result.pop("payload_json"))
        return result


def heartbeat(job_id: str, worker_id: str) -> bool:
    """Extend a running job lease only while this worker still owns it."""
    now = time.time()
    with db_connection() as conn:
        cur = conn.execute(
            """UPDATE ingestion_queue_jobs SET heartbeat_at=?
               WHERE id=? AND status='running' AND worker_id=?""",
            (now, job_id, worker_id),
        )
        return cur.rowcount == 1


def finish(job_id: str, *, worker_id: str | None = None) -> bool:
    with db_connection() as conn:
        if worker_id is None:
            cur = conn.execute(
                """UPDATE ingestion_queue_jobs
                   SET status='completed',finished_at=?,heartbeat_at=NULL,worker_id=NULL
                   WHERE id=? AND status='running'""",
                (time.time(), job_id),
            )
        else:
            cur = conn.execute(
                """UPDATE ingestion_queue_jobs
                   SET status='completed',finished_at=?,heartbeat_at=NULL,worker_id=NULL
                   WHERE id=? AND status='running' AND worker_id=?""",
                (time.time(), job_id, worker_id),
            )
        return cur.rowcount == 1


def fail_or_retry(
    job_id: str, attempts: int, error: str, *, retryable: bool = True,
    worker_id: str | None = None,
) -> str:
    now = time.time()
    if not retryable or attempts >= MAX_ATTEMPTS:
        status, available = "failed", now
    else:
        status, available = "queued", now + min(900, 2 ** attempts * 15)
    with db_connection() as conn:
        if worker_id is None:
            cur = conn.execute(
                """UPDATE ingestion_queue_jobs
                   SET status=?,available_at=?,finished_at=?,last_error=?,heartbeat_at=NULL,worker_id=NULL
                   WHERE id=? AND status='running'""",
                (status, available, now if status == "failed" else None, error[:4000], job_id),
            )
        else:
            cur = conn.execute(
                """UPDATE ingestion_queue_jobs
                   SET status=?,available_at=?,finished_at=?,last_error=?,heartbeat_at=NULL,worker_id=NULL
                   WHERE id=? AND status='running' AND worker_id=?""",
                (status, available, now if status == "failed" else None, error[:4000], job_id, worker_id),
            )
        if cur.rowcount != 1 and worker_id is not None:
            return "lease_lost"
    return status


def recover_stale() -> int:
    now = time.time()
    cutoff = now - STALE_AFTER_SECONDS
    with db_connection() as conn:
        cur = conn.execute(
            """UPDATE ingestion_queue_jobs
               SET status=CASE WHEN attempts>=? THEN 'failed' ELSE 'queued' END,
                   available_at=?, finished_at=CASE WHEN attempts>=? THEN ? ELSE NULL END,
                   last_error='worker heartbeat expired; job returned to queue',
                   worker_id=NULL, heartbeat_at=NULL
               WHERE status='running' AND COALESCE(heartbeat_at,started_at)<?""",
            (MAX_ATTEMPTS, now, MAX_ATTEMPTS, now, cutoff),
        )
        return cur.rowcount
