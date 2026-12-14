import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from catalog_arab_public_diagnosis import (  # noqa: E402
    correlate_pending_public_evidence,
    main,
    run_diagnosis,
    summarize_expansion,
    summarize_legacy_expansion,
)


def test_public_dry_run_main_writes_report_without_database_access(tmp_path, capsys):
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    pending_path = tmp_path / "pending.json"
    pending_path.write_text('{"staged_groups": []}', encoding="utf-8")
    output_path = tmp_path / "report.json"
    products = {
        "orioudh.com": [{"product_type": "Body Lotion"}] * 2,
        "perfumemarket.eu": [{"product_type": "Skincare"}],
    }

    def fetch_page(host):
        return lambda page: (200, {"products": products[host]})

    with (
        patch("catalog_arab_public_diagnosis._fetch_page", fetch_page),
        patch("catalog_arab_public_diagnosis.datetime", wraps=datetime) as clock,
        patch("sqlite3.connect", side_effect=AssertionError("database access")),
        patch.object(sys, "argv", [
            "catalog_arab_public_diagnosis.py",
            "--pending-report", str(pending_path), "--out", str(output_path),
        ]),
    ):
        clock.now.return_value = now
        assert main() == 0

    report = json.loads(output_path.read_text(encoding="utf-8"))
    assert json.loads(capsys.readouterr().out) == report
    assert report["status"] == "complete"
    assert report["read_only"] is True
    assert report["database_accessed"] is False
    assert report["pending_product_evidence"]["pending_examples_reported"] == 0
    assert report["collection"]["orioudh"]["rejected_by_reason"] == {
        "excluded_type": 2,
    }
    assert report["collection"]["perfumemarket"]["rejected_by_reason"] == {
        "not_perfume_type": 1,
    }


def test_public_dry_run_counts_rejections_for_complete_and_incomplete_catalogs():
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    products = {
        "orioudh.com": [
            {"product_type": "Body Lotion"},
            {"product_type": "Body Lotion"},
            {"product_type": ""},
        ],
        "perfumemarket.eu": [{"product_type": "Skincare"}],
    }

    for incomplete in (False, True):
        def fetch_page(host):
            def fetch(page):
                if incomplete and host == "perfumemarket.eu":
                    return 429, None
                return 200, {"products": products[host]}
            return fetch

        with patch("catalog_arab_public_diagnosis._fetch_page", fetch_page):
            report = run_diagnosis(now=now, sleep=lambda _: None)

        assert report["collection"]["orioudh"]["rejected_by_reason"] == {
            "excluded_type": 2, "unknown_product_type": 1,
        }
        assert report["collection"]["perfumemarket"]["rejected_by_reason"] == (
            {} if incomplete else {"not_perfume_type": 1}
        )
        assert report["status"] == (
            "incomplete_public_catalog" if incomplete else "complete"
        )
        assert (report["expansion"] is None) == incomplete


def test_public_dry_run_measures_exact_brand_alias_fix_without_gate_relaxation():
    proposals = [
        {
            "retailer": "orioudh", "vendor": "Christian Dior",
            "title": "Sauvage by Christian Dior - Men Perfume - EDP - 100 ml",
            "concentration": "EDP", "size_ml": 100, "sku": "shopify-1",
        },
        {
            "retailer": "perfumemarket", "vendor": "Dior",
            "title": "Dior Sauvage Eau de Parfum 100ml - Men",
            "product_type": "Perfume", "concentration": "Eau de Parfum",
            "size_ml": 100,
        },
    ]

    before = summarize_legacy_expansion(proposals)
    after = summarize_expansion(proposals)

    assert before["tier_a_variants"] == 0
    assert before["review_proposals"] == 2
    assert after["tier_a_variants"] == 1
    assert after["review_proposals"] == 0
    assert after["rejected_identities"] == 0
    assert after["review_by_reason"] == {}
    for retailer in ("orioudh", "perfumemarket"):
        assert after["attributed_by_retailer"][retailer]["tier_a"] == {
            "identities": 1, "proposals": 1,
        }
        assert after["attributed_by_retailer"][retailer]["review_by_reason"] == {}


def test_combined_attribution_exposes_tier_a_batch_truncation():
    proposals = []
    for brand in ("Brand A", "Brand B"):
        proposal = {
            "retailer": "orioudh", "vendor": brand,
            "title": f"{brand} Scent EDP 100 ml",
            "concentration": "EDP", "size_ml": 100,
        }
        proposals.extend([
            proposal,
            {
                **proposal, "retailer": "perfumemarket",
                "product_type": "Perfume",
            },
        ])

    result = summarize_expansion(proposals, max_batch=1)

    assert result["tier_a_variants"] == 1
    assert result["truncated_over_cap"] == 1
    assert result["attributed_by_retailer"]["orioudh"]["tier_a"]["proposals"] == 1
    assert result["attributed_by_retailer"]["orioudh"][
        "tier_a_truncated"
    ]["proposals"] == 1
    assert result["attributed_by_retailer"]["perfumemarket"][
        "tier_a_truncated"
    ]["proposals"] == 1


def test_public_dry_run_keeps_single_retailer_without_gtin_in_review():
    proposal = {
        "retailer": "orioudh", "vendor": "French Avenue",
        "title": "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml",
        "concentration": "EDP", "size_ml": 100, "sku": "retailer-local",
    }

    result = summarize_expansion([proposal])

    assert result["tier_a_variants"] == 0
    assert result["review_by_reason"]["single_retailer_no_gtin"] == {
        "identities": 1, "proposals": 1,
        "examples": [proposal["title"]],
    }
    assert result["attributed_by_retailer"]["orioudh"][
        "review_by_reason"
    ]["single_retailer_no_gtin"]["examples"] == [{
        "title": proposal["title"], "url": None,
    }]


def test_pending_public_evidence_matches_exact_url_or_exact_title_only():
    reason = "canonical_product_has_no_declared_variants"
    staged_report = {
        "staged_groups": [{
            "retailer": "perfumemarket", "reason": reason, "count": 3,
            "examples": [
                {
                    "title": "Liquid Brun EDP 100 ml",
                    "url": "https://www.perfumemarket.eu/products/liquid-brun",
                    "external_product_id": "pm-1",
                },
                {
                    "title": "Other Brand Scent EDP 50 ml",
                    "url": None, "external_product_id": "pm-2",
                },
                {
                    "title": "Near Match EDP 100 ml",
                    "url": None, "external_product_id": "pm-3",
                },
            ],
        }, {
            "retailer": "orioudh", "reason": reason, "count": 1,
            "examples": [{"title": "Ignored", "url": None}],
        }],
    }
    proposals = [
        {
            "vendor": "French Avenue", "title": "Liquid Brun",
            "concentration": "Eau de Parfum", "size_ml": 100,
            "gtin": "6290360375694",
            "url": "https://perfumemarket.eu/products/liquid-brun?variant=1",
        },
        {
            "vendor": "Other Brand", "title": "Other Brand Scent EDP 50 ml",
            "concentration": "Eau de Parfum", "size_ml": 50,
            "gtin": None,
            "url": "https://perfumemarket.eu/products/other-brand-scent?variant=2",
        },
        {
            "vendor": "Near Match", "title": "Near Match EDP 100 ml Extra",
            "concentration": "Eau de Parfum", "size_ml": 100,
            "gtin": None,
            "url": "https://perfumemarket.eu/products/near-match?variant=3",
        },
    ]

    report = correlate_pending_public_evidence(staged_report, proposals)

    assert report["pending_examples_reported"] == 3
    assert report["matched_publicly"] == 2
    assert report["unmatched_publicly"] == 1
    assert [row["matched_by"] for row in report["rows"]] == [
        "product_url", "exact_title", None,
    ]
    assert report["rows"][0]["public_variants"][0]["size_ml"] == 100
