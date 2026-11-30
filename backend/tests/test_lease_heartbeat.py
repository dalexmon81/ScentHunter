from __future__ import annotations

import logging
import threading

from app.workers.lease_heartbeat import LeaseHeartbeat


def test_lease_heartbeat_renews_until_context_exits():
    renewed = threading.Event()
    calls = []

    def renew(job_id: str, worker_id: str) -> bool:
        calls.append((job_id, worker_id))
        renewed.set()
        return True

    with LeaseHeartbeat(
        renew, "job-123", "worker-a", logging.getLogger("test.lease"),
        interval_seconds=1,
    ):
        assert renewed.wait(timeout=3)

    assert calls == [("job-123", "worker-a")]


def test_lease_heartbeat_stops_when_ownership_is_lost():
    lost = threading.Event()

    def renew(_job_id: str, _worker_id: str) -> bool:
        lost.set()
        return False

    with LeaseHeartbeat(
        renew, "job-456", "worker-b", logging.getLogger("test.lease"),
        interval_seconds=1,
    ):
        assert lost.wait(timeout=3)

