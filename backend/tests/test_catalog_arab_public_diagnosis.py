import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from catalog_arab_public_diagnosis import (  # noqa: E402
    summarize_expansion,
    summarize_legacy_expansion,
)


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
