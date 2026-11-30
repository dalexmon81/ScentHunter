from datetime import datetime, timedelta, timezone

from app.monitoring.operations_metrics import build_operations_alerts


def test_healthy_connector_and_recent_queue_have_no_alerts():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alerts = build_operations_alerts(
        stores=[{
            "slug": "bplatz",
            "name": "Bplatz",
            "status": "active",
            "quarantined": False,
            "consecutive_failures": 0,
            "last_successful_sync_at": now - timedelta(hours=2),
        }],
        oldest_queued_at=now - timedelta(minutes=5),
        oldest_running_at=now - timedelta(minutes=2),
        now=now,
    )
    assert alerts == []


def test_quarantine_is_critical_and_hides_redundant_streak_alert():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alerts = build_operations_alerts(
        stores=[{
            "slug": "sabina-es",
            "name": "Sabina",
            "status": "quarantined",
            "quarantined": True,
            "consecutive_failures": 8,
            "last_successful_sync_at": now - timedelta(days=2),
        }],
        oldest_queued_at=None,
        oldest_running_at=None,
        now=now,
    )
    assert alerts == [{
        "severity": "critical",
        "code": "connector_quarantined",
        "subject": "sabina-es",
        "message": "Sabina is quarantined and is not eligible for public offers.",
    }]


def test_stale_sync_failure_streak_and_queue_age_create_actionable_alerts():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alerts = build_operations_alerts(
        stores=[{
            "slug": "deloox-be",
            "name": "Deloox",
            "status": "active",
            "quarantined": False,
            "consecutive_failures": 3,
            "last_successful_sync_at": now - timedelta(hours=27),
        }],
        oldest_queued_at=now - timedelta(minutes=31),
        oldest_running_at=now - timedelta(minutes=16),
        now=now,
    )
    assert {row["code"] for row in alerts} == {
        "connector_failure_streak",
        "connector_sync_stale",
        "queue_wait_too_long",
        "queue_job_stuck",
    }
    assert all(row["severity"] == "warning" for row in alerts)


def test_missing_successful_sync_is_reported():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alerts = build_operations_alerts(
        stores=[{
            "slug": "easycosmetic-de",
            "name": "Easycosmetic",
            "status": "active",
            "quarantined": False,
            "consecutive_failures": 0,
            "last_successful_sync_at": None,
        }],
        oldest_queued_at=None,
        oldest_running_at=None,
        now=now,
    )
    assert [row["code"] for row in alerts] == ["connector_never_synced"]


def test_threshold_boundaries_do_not_alert_until_exceeded():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    alerts = build_operations_alerts(
        stores=[{
            "slug": "bplatz",
            "name": "Bplatz",
            "status": "active",
            "quarantined": False,
            "consecutive_failures": 2,
            "last_successful_sync_at": now - timedelta(hours=26),
        }],
        oldest_queued_at=now - timedelta(minutes=30),
        oldest_running_at=now - timedelta(minutes=15),
        now=now,
    )
    assert alerts == []
