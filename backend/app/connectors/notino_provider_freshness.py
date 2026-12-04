"""Freshness policy for third-party Notino observations.

API.SH documents fetched_at as the time data was fetched from the source.
We request fresh=1 and only accept uncached observations no older than 15 min.
This is provider-observed time, never represented as Notino's own updated_at.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

MAX_PROVIDER_AGE = timedelta(minutes=15)


def apish_observed_at(record: Mapping[str, Any]) -> datetime | None:
    if record.get("source") != "api_sh_notino":
        return None
    if record.get("provider_cached") is not False:
        return None
    value = record.get("provider_fetched_at")
    if not value:
        return None
    try:
        observed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if observed.tzinfo is None:
        return None
    observed = observed.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if observed > now + timedelta(minutes=2):
        return None
    if now - observed > MAX_PROVIDER_AGE:
        return None
    return observed
