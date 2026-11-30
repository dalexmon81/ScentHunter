"""Background renewal for queue leases while synchronous handlers are running."""
from __future__ import annotations

import threading
from typing import Callable


class LeaseHeartbeat:
    """Renew a worker-owned queue lease until the handler exits."""

    def __init__(
        self,
        renew: Callable[[str, str], bool],
        job_id: str,
        worker_id: str,
        logger,
        *,
        interval_seconds: int = 60,
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("heartbeat interval must be positive")
        self._renew = renew
        self._job_id = str(job_id)
        self._worker_id = worker_id
        self._logger = logger
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"queue-heartbeat-{self._job_id[:8]}",
            daemon=True,
        )

    def __enter__(self) -> "LeaseHeartbeat":
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._stop.set()
        self._thread.join(timeout=35)
        if self._thread.is_alive():
            self._logger.error(
                "Queue heartbeat thread did not stop promptly job=%s worker=%s",
                self._job_id, self._worker_id,
            )

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                renewed = self._renew(self._job_id, self._worker_id)
                if not renewed:
                    self._logger.error(
                        "Queue lease ownership lost job=%s worker=%s",
                        self._job_id, self._worker_id,
                    )
                    return
            except Exception:
                # A transient database failure is logged and retried on the
                # next interval; the queue's stale-lease recovery remains the
                # fallback if renewal cannot be restored.
                self._logger.exception(
                    "Queue heartbeat failed job=%s worker=%s",
                    self._job_id, self._worker_id,
                )
