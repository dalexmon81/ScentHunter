import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from catalog_matching_diagnosis import aggregate_matching_report


def test_aggregate_matching_report_separates_retailer_and_reason():
    rows = [
        {"store": "easycosmetic-de", "reason": "no_exact", "title": "A",
         "url": "https://example.test/a"},
        {"store": "easycosmetic-de", "reason": "no_exact", "title": "B",
         "url": "https://example.test/b"},
        {"store": "sabina-es", "reason": "incomplete", "title": "C",
         "url": "https://example.test/c"},
        {"store": "sabina-es", "reason": None, "title": "D"},
    ]
    diagnosis = {
        "created_at": "2026-12-14T01:00:00+00:00",
        "detail": {"pending_by_reason": {"easycosmetic-de:no_exact": 2}},
    }
    cycle = {
        "created_at": "2026-12-14T02:00:00+00:00",
        "detail": {"shopify": {
            "orioudh": {"promoted": 3},
            "perfumemarket": {"promoted": 2},
        }},
    }

    report = aggregate_matching_report(
        rows, diagnosis, cycle, examples_per_group=1,
    )

    assert report["staged_pending_total"] == 4
    assert report["staged_by_retailer"]["easycosmetic-de"] == {
        "total": 2, "by_reason": {"no_exact": 2},
    }
    assert report["staged_by_reason"] == {
        "no_exact": 2, "incomplete": 1, "unknown": 1,
    }
    no_exact = next(
        group for group in report["staged_groups"]
        if group["retailer"] == "easycosmetic-de"
        and group["reason"] == "no_exact"
    )
    assert no_exact["count"] == 2
    assert no_exact["examples"] == [{
        "title": "A", "url": "https://example.test/a",
        "external_product_id": None, "updated_at": None,
    }]
    assert report["latest_ledger"]["pending_by_reason"] == {
        "easycosmetic-de:no_exact": 2,
    }
    assert report["latest_ledger"]["shopify_by_retailer"] == {
        "orioudh": {"promoted": 3},
        "perfumemarket": {"promoted": 2},
    }
    assert aggregate_matching_report(
        rows, diagnosis, cycle, examples_per_group=1,
    ) == report


def test_aggregate_matching_report_without_ledger_rows():
    report = aggregate_matching_report([], None, None)
    assert report["staged_pending_total"] == 0
    assert report["staged_by_retailer"] == {}
    assert report["staged_by_reason"] == {}
    assert report["latest_ledger"]["pending_by_reason"] == {}
    assert report["latest_ledger"]["shopify_by_retailer"] == {}


def test_aggregate_matching_report_can_retain_all_targeted_pending_examples():
    rows = [
        {
            "store": "perfumemarket",
            "reason": "canonical_product_has_no_declared_variants",
            "title": f"Product {index}",
            "url": f"https://perfumemarket.eu/products/{index}",
        }
        for index in range(9)
    ]

    report = aggregate_matching_report(
        rows, None, None, examples_per_group=1,
        example_limits={
            ("perfumemarket", "canonical_product_has_no_declared_variants"): 9,
        },
    )

    assert len(report["staged_groups"][0]["examples"]) == 9
