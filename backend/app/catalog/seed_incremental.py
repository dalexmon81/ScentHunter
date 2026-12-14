"""Incremental catalog seed planning (deploy speed).

The deploy seed used to re-walk every product/variant with per-row queries
and flushes on every deploy (~2m21s of silence), even when the catalog had
not changed at all. This module is pure logic (no DB, no I/O):

- ``catalog_fingerprint`` hashes the merged catalog + store flags + seed
  version. Same fingerprint as the last successful seed => skip the whole
  catalog walk (store seeding still runs: it is cheap and carries the
  quarantine/reactivation guard).
- ``plan_incremental`` hashes each product together with its variants, so
  when the catalog does change only new/changed products are processed.
  Removed products are reported but never deleted (same behaviour as the
  full seed: identities are never destroyed by a deploy).
- ``progress_line`` formats flushed progress logs so a long seed is never
  silent again.

Safety: any doubt (no previous fingerprint, version bump, flag change,
hash mismatch) means "run the seed". Skipping is only ever an optimisation
for a provably identical input that already seeded successfully.
"""
from __future__ import annotations

import hashlib
import json

# Bump when seed semantics change (new fields, new guards, backfills):
# a version change invalidates every stored fingerprint and forces a
# full seed on the next deploy.
SEED_VERSION = 1

STATE_KEY = "catalog_seed_fingerprint"
PRODUCT_HASHES_KEY = "catalog_seed_product_hashes"


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def catalog_fingerprint(raw: dict, store_flags: dict, seed_version: int = SEED_VERSION) -> str:
    """Fingerprint of everything that can change the seed outcome."""
    payload = {
        "seed_version": seed_version,
        "store_flags": {k: bool(v) for k, v in sorted(store_flags.items())},
        "products": raw.get("products") or [],
        "variants": raw.get("variants") or [],
        "brands": raw.get("brands") or [],
    }
    return _sha256(_canonical(payload))


def product_fingerprint(product: dict, variants: list[dict]) -> str:
    """Fingerprint of one product plus all its declared variants."""
    ordered = sorted(variants, key=lambda v: str(v.get("variant_id") or ""))
    return _sha256(_canonical({"product": product, "variants": ordered}))


def product_hashes(products: list[dict], by_product: dict[str, list[dict]]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for product in products:
        pid = str(product.get("product_id") or "").strip()
        if pid:
            hashes[pid] = product_fingerprint(product, by_product.get(pid, []))
    return hashes


def plan_incremental(
    products: list[dict],
    by_product: dict[str, list[dict]],
    previous_hashes: dict | None,
) -> dict:
    """Decide which products need processing.

    Returns changed/unchanged/removed product ids plus the new hash map
    to persist after a successful seed. No previous hashes => everything
    is changed (first run / state lost => full seed, never a guess).
    """
    current = product_hashes(products, by_product)
    previous = previous_hashes if isinstance(previous_hashes, dict) else {}
    changed = [pid for pid, h in current.items() if previous.get(pid) != h]
    unchanged = [pid for pid, h in current.items() if previous.get(pid) == h]
    removed = [pid for pid in previous if pid not in current]
    return {
        "changed": changed,
        "unchanged": unchanged,
        "removed": removed,
        "hashes": current,
        "full": not previous,
    }


def decide_skip(previous_fingerprint, current_fingerprint: str) -> bool:
    """Skip only on an exact fingerprint match with a previous success."""
    return bool(previous_fingerprint) and previous_fingerprint == current_fingerprint


def progress_line(phase: str, done: int, total: int, elapsed_s: float) -> str:
    pct = (100.0 * done / total) if total else 100.0
    return f"SEED_PROGRESS phase={phase} done={done}/{total} pct={pct:.0f} elapsed={elapsed_s:.1f}s"


def state_table_ddl(dialect_name: str) -> str:
    """CREATE TABLE for automation_state, portable PG/SQLite.

    TIMESTAMPTZ is PostgreSQL-only vocabulary; SQLite accepts unknown type
    names but we keep the DDL honest per dialect anyway.
    """
    ts_type = "TIMESTAMPTZ" if dialect_name == "postgresql" else "TIMESTAMP"
    return (
        "CREATE TABLE IF NOT EXISTS automation_state "
        f"(key TEXT PRIMARY KEY, value JSON, updated_at {ts_type})"
    )


def state_upsert_statement(dialect_name: str) -> str:
    """Portable upsert for the seed fingerprint in automation_state.

    Never uses now(): SQLite has no such function (it broke the fingerprint
    write there), so the timestamp is always a bound parameter computed in
    Python. CAST(:value AS JSON) is PostgreSQL-only too: on SQLite it
    silently coerces the JSON text to 0, so only PostgreSQL gets the cast.
    """
    value_expr = "CAST(:value AS JSON)" if dialect_name == "postgresql" else ":value"
    return (
        "INSERT INTO automation_state (key, value, updated_at) "
        f"VALUES (:key, {value_expr}, :updated_at) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
        "updated_at = EXCLUDED.updated_at"
    )


def state_upsert_params(key: str, value, updated_at: str | None = None) -> dict:
    """Bind params for state_upsert_statement; ISO-8601 UTC timestamp."""
    if updated_at is None:
        from datetime import datetime, timezone

        updated_at = datetime.now(timezone.utc).isoformat()
    return {"key": key, "value": json.dumps(value), "updated_at": updated_at}


def parse_state_value(row):
    """Tolerant read of an automation_state value; corrupt => None.

    The deploy crashed with json.JSONDecodeError "Extra data" when the
    stored value was not a single JSON document (concatenated/legacy
    writes). Seed state is only an optimisation hint: any doubt must
    mean "no previous state" => full seed, which then overwrites the
    corrupt row via the upsert. Never raise, never guess a skip.

    Accepted shapes: already-parsed dict/list/number/bool (JSON column),
    JSON text, double-encoded JSON text (unwrapped), bytes, and a plain
    fingerprint token stored without JSON quoting. Anything else --
    empty, truncated, concatenated documents ("Extra data"), invalid
    UTF-8 -- returns None.
    """
    if row is None or isinstance(row, (dict, list, int, float, bool)):
        return row
    if isinstance(row, (bytes, bytearray)):
        try:
            row = bytes(row).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(row, str):
        return None
    text_value = row.strip()
    if not text_value:
        return None
    # Unwrap (possibly double-encoded) JSON, at most twice.
    for _ in range(3):
        if not text_value[:1] in ('"', "{", "["):
            # Plain token (e.g. unquoted hex fingerprint): return as-is;
            # decide_skip only skips on an exact match, so garbage here
            # simply mismatches and forces a full seed.
            return text_value
        try:
            parsed = json.loads(text_value)
        except (ValueError, TypeError):
            # Includes "Extra data" from concatenated documents: corrupt
            # state, do not trust even the first document.
            return None
        if isinstance(parsed, str):
            text_value = parsed.strip()
            if not text_value:
                return None
            continue
        return parsed
    return None
