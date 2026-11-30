"""Bounded, read-only capture of the two persisted search engines.

The capture functions are injected so tests can prove exactly which search
functions run. No retailer connector, scraper, worker, snapshot persistence,
or rollout control is available from this module.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .shadow_runtime import (
    adapt_legacy_matcher_results,
    adapt_postgres_catalog_result,
    compare_captured_search_outputs,
)


def _legacy_concentration(record: Mapping[str, Any]) -> str | None:
    explicit = record.get("concentration")
    if isinstance(explicit, str) and explicit.strip():
        return " ".join(explicit.split())
    title = " ".join(
        str(record.get(key) or "")
        for key in ("name", "title", "product_name", "canonical_name")
    )
    try:
        from product_matcher import normalize_concentration
    except ImportError:
        return None
    value = normalize_concentration(title)
    return value or None


def capture_search_comparison(
    query: str,
    *,
    legacy_search: Callable[[str, int], Sequence[Mapping[str, Any]]],
    legacy_match: Callable[[Mapping[str, Any], str], Mapping[str, Any] | None],
    catalog_search: Callable[[str], Mapping[str, Any]],
    limit: int = 20,
) -> dict[str, Any]:
    """Capture each persisted engine once, adapt, and compare in memory only."""
    normalized_query = str(query or "").strip()
    if not normalized_query or len(normalized_query) > 120:
        raise ValueError("query must contain 1 to 120 characters")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("limit must be an integer between 1 and 50")

    raw_legacy = legacy_search(normalized_query, limit)
    if not isinstance(raw_legacy, Sequence) or isinstance(raw_legacy, (str, bytes)):
        raise TypeError("legacy_search must return a sequence of rows")

    legacy_matches: list[Mapping[str, Any] | None] = []
    for row in raw_legacy:
        if not isinstance(row, Mapping):
            legacy_matches.append(None)
            continue
        match = legacy_match(row, normalized_query)
        if isinstance(match, Mapping):
            enriched = dict(match)
            if not enriched.get("concentration"):
                concentration = _legacy_concentration(row)
                if concentration:
                    enriched["concentration"] = concentration
            legacy_matches.append(enriched)
        else:
            legacy_matches.append(None)

    legacy_snapshot = adapt_legacy_matcher_results(raw_legacy, legacy_matches)
    catalog_payload = catalog_search(normalized_query)
    catalog_snapshot = adapt_postgres_catalog_result(catalog_payload)
    comparison = compare_captured_search_outputs(legacy_snapshot, catalog_snapshot)
    comparison.update({
        "mode": "read-only-live-shadow-capture",
        "query": normalized_query,
        "legacy_raw_row_count": len(raw_legacy),
        "legacy_comparable_product_count": len(legacy_snapshot["results"]),
        "catalog_comparable_product_count": len(catalog_snapshot["results"]),
        "legacy_uncomparable_count": len(legacy_snapshot.get("uncomparable", [])),
        "catalog_uncomparable_count": len(catalog_snapshot.get("uncomparable", [])),
        "snapshot_persisted": False,
        "retailer_requests": 0,
        "scraping_started": False,
        "workers_started": False,
        "production_traffic_replayed": False,
        "database_mutated": False,
    })
    return comparison
