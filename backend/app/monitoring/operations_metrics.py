"""Deterministic operational metrics and alert thresholds for the catalog runtime.

These rules generate dashboard alerts only. They never mutate connector or queue
state and deliberately avoid paging/notification integrations.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

SYNC_STALE_AFTER = timedelta(hours=26)
QUEUE_WAIT_WARNING_AFTER = timedelta(minutes=30)
QUEUE_RUNNING_WARNING_AFTER = timedelta(minutes=15)
CONNECTOR_FAILURE_WARNING_AT = 3


def utc_datetime(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def build_operations_alerts(
    *,
    stores: list[dict[str, Any]],
    oldest_queued_at: datetime | None,
    oldest_running_at: datetime | None,
    now: datetime,
) -> list[dict[str, str]]:
    """Build stable, threshold-based alerts from a read-only operations snapshot."""
    now = utc_datetime(now)
    alerts: list[dict[str, str]] = []

    for store in stores:
        slug = str(store["slug"])
        name = str(store.get("name") or slug)
        if store.get("quarantined") or store.get("status") == "quarantined":
            alerts.append({
                "severity": "critical",
                "code": "connector_quarantined",
                "subject": slug,
                "message": f"{name} is quarantined and is not eligible for public offers.",
            })
            continue

        failures = int(store.get("consecutive_failures") or 0)
        if failures >= CONNECTOR_FAILURE_WARNING_AT:
            alerts.append({
                "severity": "warning",
                "code": "connector_failure_streak",
                "subject": slug,
                "message": f"{name} has {failures} consecutive connector failures.",
            })

        last_success = store.get("last_successful_sync_at")
        if last_success is None:
            alerts.append({
                "severity": "warning",
                "code": "connector_never_synced",
                "subject": slug,
                "message": f"{name} has no recorded successful sync.",
            })
        else:
            age = now - utc_datetime(last_success)
            if age > SYNC_STALE_AFTER:
                alerts.append({
                    "severity": "warning",
                    "code": "connector_sync_stale",
                    "subject": slug,
                    "message": f"{name} has not completed a successful sync within 26 hours.",
                })

    if oldest_queued_at is not None:
        age = now - utc_datetime(oldest_queued_at)
        if age > QUEUE_WAIT_WARNING_AFTER:
            alerts.append({
                "severity": "warning",
                "code": "queue_wait_too_long",
                "subject": "ingestion_queue",
                "message": "The oldest queued ingestion job has waited more than 30 minutes.",
            })

    if oldest_running_at is not None:
        age = now - utc_datetime(oldest_running_at)
        if age > QUEUE_RUNNING_WARNING_AFTER:
            alerts.append({
                "severity": "warning",
                "code": "queue_job_stuck",
                "subject": "ingestion_queue",
                "message": "At least one ingestion job has been running for more than 15 minutes.",
            })

    return sorted(alerts, key=lambda row: (0 if row["severity"] == "critical" else 1, row["code"], row["subject"]))
