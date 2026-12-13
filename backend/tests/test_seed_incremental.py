"""Tests for incremental seed planning (deploy speed). Pure logic only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.catalog.seed_incremental import (  # noqa: E402
    catalog_fingerprint,
    decide_skip,
    parse_state_value,
    plan_incremental,
    progress_line,
    state_table_ddl,
    state_upsert_params,
    state_upsert_statement,
)

RAW = {
    "products": [
        {"product_id": "p1", "brand_name": "Azzaro", "canonical_name": "The Most Wanted"},
        {"product_id": "p2", "brand_name": "Rasasi", "canonical_name": "Hawas Kobra"},
    ],
    "variants": [
        {"product_id": "p1", "variant_id": "v1", "size_ml": 100},
        {"product_id": "p2", "variant_id": "v2", "size_ml": 100},
    ],
    "brands": [],
}
FLAGS = {"sabina": True, "bplatz": True}


def _by_product(raw):
    by = {}
    for v in raw["variants"]:
        by.setdefault(v["product_id"], []).append(v)
    return by


def test_fingerprint_stable_and_sensitive():
    a = catalog_fingerprint(RAW, FLAGS)
    assert a == catalog_fingerprint(dict(RAW), dict(FLAGS))
    changed = {"products": RAW["products"], "variants": [
        {"product_id": "p1", "variant_id": "v1", "size_ml": 50},
        RAW["variants"][1],
    ], "brands": []}
    assert a != catalog_fingerprint(changed, FLAGS)
    assert a != catalog_fingerprint(RAW, {"sabina": True, "bplatz": False})
    assert a != catalog_fingerprint(RAW, FLAGS, seed_version=999)


def test_decide_skip_only_exact_match():
    fp = catalog_fingerprint(RAW, FLAGS)
    assert decide_skip(fp, fp) is True
    assert decide_skip(None, fp) is False
    assert decide_skip("", fp) is False
    assert decide_skip("other", fp) is False


def test_first_run_everything_changed():
    plan = plan_incremental(RAW["products"], _by_product(RAW), None)
    assert plan["full"] is True
    assert sorted(plan["changed"]) == ["p1", "p2"]
    assert plan["unchanged"] == [] and plan["removed"] == []


def test_unchanged_products_skipped():
    first = plan_incremental(RAW["products"], _by_product(RAW), None)
    second = plan_incremental(RAW["products"], _by_product(RAW), first["hashes"])
    assert second["changed"] == []
    assert sorted(second["unchanged"]) == ["p1", "p2"]


def test_only_changed_product_processed():
    first = plan_incremental(RAW["products"], _by_product(RAW), None)
    raw2 = {"products": RAW["products"], "variants": [
        {"product_id": "p1", "variant_id": "v1", "size_ml": 100, "gtin": "3614273626066"},
        RAW["variants"][1],
    ]}
    plan = plan_incremental(raw2["products"], _by_product(raw2), first["hashes"])
    assert plan["changed"] == ["p1"]
    assert plan["unchanged"] == ["p2"]


def test_removed_reported_never_deleted():
    first = plan_incremental(RAW["products"], _by_product(RAW), None)
    plan = plan_incremental(RAW["products"][:1], {"p1": [RAW["variants"][0]]}, first["hashes"])
    assert plan["removed"] == ["p2"]
    assert plan["changed"] == []


def test_variant_order_does_not_change_hash():
    products = [{"product_id": "p1", "brand_name": "X", "canonical_name": "Y"}]
    v = [{"product_id": "p1", "variant_id": "a"}, {"product_id": "p1", "variant_id": "b"}]
    a = plan_incremental(products, {"p1": v}, None)["hashes"]
    b = plan_incremental(products, {"p1": list(reversed(v))}, None)["hashes"]
    assert a == b


def test_progress_line_format():
    line = progress_line("products", 25, 100, 3.24)
    assert "phase=products" in line and "done=25/100" in line and "pct=25" in line
    assert "pct=100" in progress_line("products", 0, 0, 0.0)


def test_state_upsert_never_uses_now():
    for dialect in ("postgresql", "sqlite"):
        stmt = state_upsert_statement(dialect)
        assert "now()" not in stmt
        assert ":updated_at" in stmt
    assert "CAST(:value AS JSON)" in state_upsert_statement("postgresql")
    # SQLite CAST AS JSON coerces the text to 0: must not be used there.
    assert "CAST" not in state_upsert_statement("sqlite")
    assert "TIMESTAMPTZ" in state_table_ddl("postgresql")
    assert "TIMESTAMPTZ" not in state_table_ddl("sqlite")


def test_state_upsert_sqlite_roundtrip():
    import json as _json
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.execute(state_table_ddl("sqlite"))
    stmt = state_upsert_statement("sqlite")
    conn.execute(stmt, state_upsert_params(
        "catalog_seed_fingerprint", "abc123", "2026-12-13T04:00:00+00:00"))
    conn.execute(stmt, state_upsert_params(
        "catalog_seed_fingerprint", "def456", "2026-12-13T05:00:00+00:00"))
    rows = conn.execute(
        "SELECT key, value, updated_at FROM automation_state").fetchall()
    assert rows == [("catalog_seed_fingerprint", '"def456"',
                     "2026-12-13T05:00:00+00:00")]
    assert _json.loads(rows[0][1]) == "def456"
    # Default timestamp is generated in Python, ISO-8601 UTC.
    params = state_upsert_params("k", {"a": 1})
    assert params["updated_at"].endswith("+00:00")
    assert _json.loads(params["value"]) == {"a": 1}

def test_parse_state_value_extra_data_is_corrupt_not_crash():
    # Deploy crash: concatenated JSON documents in automation_state.
    assert parse_state_value('{"a": 1}{"b": 2}') is None
    assert parse_state_value('"abc123"extra') is None
    assert parse_state_value('{"a": 1} garbage') is None


def test_parse_state_value_corrupt_shapes_return_none():
    assert parse_state_value(None) is None
    assert parse_state_value("") is None
    assert parse_state_value("   ") is None
    assert parse_state_value("{not json") is None
    assert parse_state_value("[1, 2") is None
    assert parse_state_value(b"\xff\xfe{") is None
    assert parse_state_value(object()) is None


def test_parse_state_value_valid_shapes():
    assert parse_state_value({"x": 1}) == {"x": 1}          # JSON column
    assert parse_state_value('{"x": 1}') == {"x": 1}        # JSON text
    assert parse_state_value('"abc123"') == "abc123"        # fingerprint
    assert parse_state_value("abc123") == "abc123"          # plain token
    assert parse_state_value(b'{"x": 1}') == {"x": 1}       # bytes
    # Double-encoded hashes unwrap to the dict plan_incremental expects.
    assert parse_state_value('"{\\"p1\\": \\"h1\\"}"') == {"p1": "h1"}
    # Corrupt previous state can never authorise a skip.
    assert decide_skip(parse_state_value('{"a":1}{"b":2}'), "abc123") is False


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("ALL PASS")
