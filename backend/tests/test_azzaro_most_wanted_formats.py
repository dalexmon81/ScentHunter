"""Regression tests for Azzaro The Most Wanted bottle formats.

Piero's rule (2026-12-11): ScentHunter shows every format that exists
for a perfume. For the three Azzaro The Most Wanted fragrances the real
bottle formats are EDP Intense 50/100/150 ml, EDT Intense 50/100 ml and
Parfum Intense 50/100/150 ml (30/75 ml do not exist; only 10 ml minis
and gift sets, which are not bottle formats). The base catalog missed
the EDP 150 ml variant; it is declared in
azzaro_verified_catalog_additions.json with retailer evidence and no
GTIN (none proven).
"""
from __future__ import annotations

import json
from pathlib import Path

from scripts.seed_catalog import validate_catalog
from scenthunter_next_engine.catalog_repository import merge_supplemental_catalog


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
CATALOG = BACKEND / "product_catalog.json"


def _merged_variants_by_product():
    raw = json.loads(CATALOG.read_text(encoding="utf-8"))
    merged = merge_supplemental_catalog(raw, CATALOG)
    products, variants_by_product, blocked = validate_catalog(merged)
    assert blocked == []
    return {row["product_id"]: row for row in products}, variants_by_product


def test_azzaro_most_wanted_edp_has_50_100_150_ml():
    products, variants_by_product = _merged_variants_by_product()
    product = products["SH-AUTO-0002"]
    assert product["canonical_name"] == "The Most Wanted Eau de Parfum Intense"
    variants = variants_by_product["SH-AUTO-0002"]
    assert sorted(int(row["size_ml"]) for row in variants) == [50, 100, 150]
    variant_150 = next(row for row in variants if int(row["size_ml"]) == 150)
    assert variant_150["variant_id"] == "VAR-SH-AUTO-0002-EDP-150"
    # No GTIN is proven for the 150 ml variant: none may be attached.
    assert not (variant_150.get("gtin") or variant_150.get("gtins"))
    assert variant_150["is_tester"] is False
    assert variant_150["is_refill"] is False
    assert variant_150["is_gift_set"] is False
    assert variant_150["is_mini"] is False


def test_azzaro_most_wanted_edt_and_parfum_formats_unchanged():
    products, variants_by_product = _merged_variants_by_product()
    edt = products["SH-AUTO-0012"]
    assert edt["canonical_name"] == "The Most Wanted Eau de Toilette Intense"
    assert sorted(
        int(row["size_ml"]) for row in variants_by_product["SH-AUTO-0012"]
    ) == [50, 100]
    parfum = products["SH-0012"]
    assert parfum["canonical_name"] == "The Most Wanted Parfum"
    assert sorted(
        int(row["size_ml"]) for row in variants_by_product["SH-0012"]
    ) == [50, 100, 150]
