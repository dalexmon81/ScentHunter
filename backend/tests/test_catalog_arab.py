import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.catalog.catalog_arab import expand_catalog, gs1_valid

LB_PM = {"retailer": "perfumemarket", "vendor": "French Avenue",
         "title": "French Avenue Liquid Brun 100ml EDP - Men",
         "product_type": "Perfume", "size_ml": 100,
         "sku": "6290360375694",
         "url": "https://perfumemarket.eu/products/liquid-brun"}
LB_OR = {"retailer": "orioudh", "vendor": "French Avenue",
         "title": "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml",
         "size_ml": 100, "sku": "309091",
         "url": "https://orioudh.com/products/liquid-brun"}


def test_gtin_liquid_brun_valid():
    assert gs1_valid("6290360375694")


def test_perfumemarket_gtin_tier_a_seed():
    r = expand_catalog([LB_PM])
    assert r["counts"]["seed_variants"] == 1
    v = r["additions"]["variants"][0]
    assert v["gtins"] == ["6290360375694"]
    assert v["product_id"] == r["additions"]["products"][0]["product_id"]
    assert v["product_id"].startswith("SH-ARAB-")
    assert r["additions"]["products"][0]["concentration"] == \
        "Eau de Parfum"


def test_orioudh_alone_review_not_seed():
    r = expand_catalog([LB_OR])  # SKU Orioudh non e' GTIN
    assert r["counts"]["seed_variants"] == 0
    assert r["review_queue"][0]["reason"] == "single_retailer_no_gtin"


def test_two_retailers_corroborate():
    p = dict(LB_OR, retailer="parfumcity")
    r = expand_catalog([LB_OR, p])
    assert r["counts"]["seed_variants"] == 1
    assert r["additions"]["variants"][0]["gtins"] == []


def test_shared_normalization_corroborates_exact_canonical_brand_alias():
    orioudh = {
        "retailer": "orioudh",
        "vendor": "Christian Dior",
        "title": "Sauvage by Christian Dior - Men Perfume - EDP - 100 ml",
        "size_ml": 100,
        "sku": "shopify-variant-123",
    }
    perfumemarket = {
        "retailer": "perfumemarket",
        "vendor": "Dior",
        "title": "Dior Sauvage Eau de Parfum 100ml - Men",
        "product_type": "Perfume",
        "size_ml": 100,
    }
    result = expand_catalog([orioudh, perfumemarket])
    assert result["counts"]["seed_variants"] == 1
    assert result["counts"]["review"] == 0
    assert result["additions"]["variants"][0]["gtins"] == []


def test_non_standard_pack_is_not_collapsed_to_regular_bottle():
    result = expand_catalog([
        dict(LB_OR, title="Liquid Brun 2 x 50 ml EDP", size_ml=100),
        dict(LB_OR, retailer="parfumcity",
             title="Liquid Brun 2 x 50 ml EDP", size_ml=100),
    ])
    assert result["counts"]["seed_variants"] == 0
    assert result["rejected"]["non_standard_sellable_format"] == 2


def test_format_metadata_conflict_fails_closed():
    result = expand_catalog([
        dict(LB_OR, title="Liquid Brun Gift Set EDP 100 ml",
             is_gift_set=False),
    ])
    assert result["rejected"]["format_metadata_conflict"] == 1


def test_fractional_size_is_not_seeded_as_a_canonical_variant():
    result = expand_catalog([
        dict(LB_OR, retailer="orioudh", size_ml=100.5),
        dict(LB_OR, retailer="parfumcity", size_ml=100.5),
    ])
    assert result["counts"]["seed_variants"] == 0
    assert result["rejected"]["incomplete_identity"] == 2


def test_perfumemarket_non_perfume_rejected():
    r = expand_catalog([dict(LB_PM, product_type="Skincare")])
    assert r["rejected"]["perfumemarket_not_perfume_type"] == 1
    assert r["counts"]["seed_variants"] == 0


def test_invalid_gtin_rejected():
    r = expand_catalog([dict(LB_PM, sku="6290360375695")])
    assert r["rejected"]["gtin_invalid"] == 1


def test_gtin_conflict_two_identities():
    other = dict(LB_PM, vendor="Armaf",
                 title="Armaf Odyssey 100ml EDP")
    r = expand_catalog([LB_PM, other])
    assert r["counts"]["seed_variants"] == 0
    assert r["rejected"]["gtin_conflict"] == 2


def test_incomplete_identity_rejected():
    r = expand_catalog([{"retailer": "orioudh", "vendor": "Lattafa",
                         "title": "Khamrah", "size_ml": None}])
    assert r["rejected"]["incomplete_identity"] == 1


def test_already_in_catalog_skipped():
    key = ("french avenue", "liquid brun", "EDP", 100.0)
    r = expand_catalog([LB_PM], {key})
    assert r["rejected"]["already_in_catalog"] == 1
    assert r["counts"]["seed_variants"] == 0


def test_batch_cap_clamped():
    props = [dict(LB_PM, vendor=f"Brand{i}",
                  title=f"Brand{i} Scent{i} 100ml EDP",
                  sku="6290360375694") for i in range(3)]
    # stesso GTIN su identita' diverse = conflitto, usa GTIN assenti
    props = [dict(p, sku="", retailer="orioudh") for p in props]
    props += [dict(p, retailer="parfumcity") for p in props]
    r = expand_catalog(props, max_batch=2)
    assert r["counts"]["seed_variants"] == 2
    assert r["counts"]["truncated_over_cap"] == 1


def test_same_fragrance_variants_share_one_product_identity():
    edp_100_a = dict(LB_OR, retailer="orioudh", size_ml=100)
    edp_100_b = dict(LB_OR, retailer="parfumcity", size_ml=100)
    edp_50_a = dict(LB_OR, retailer="orioudh",
                    title="Liquid Brun by French Avenue - Men Perfume - EDP - 50 ml",
                    size_ml=50)
    edp_50_b = dict(edp_50_a, retailer="parfumcity")
    extrait_100_a = dict(LB_OR, retailer="orioudh",
                         title="Liquid Brun by French Avenue - Extrait - 100 ml",
                         concentration="Extrait", size_ml=100)
    extrait_100_b = dict(extrait_100_a, retailer="parfumcity")
    r = expand_catalog([edp_100_a, edp_100_b, edp_50_a, edp_50_b,
                        extrait_100_a, extrait_100_b])
    products = r["additions"]["products"]
    variants = r["additions"]["variants"]
    assert len(products) == 1
    assert len(variants) == 3
    assert len({v["product_id"] for v in variants}) == 1
    assert len({v["variant_id"] for v in variants}) == 3


class TestStableArabProductIdentity(unittest.TestCase):
    def test_same_fragrance_variants_share_one_product_identity(self):
        edp_100_a = dict(LB_OR, retailer="orioudh", size_ml=100)
        edp_100_b = dict(LB_OR, retailer="parfumcity", size_ml=100)
        edp_50_a = dict(LB_OR, retailer="orioudh", size_ml=50)
        edp_50_b = dict(LB_OR, retailer="parfumcity", size_ml=50)
        extrait_100_a = dict(
            LB_OR, retailer="orioudh",
            title="Liquid Brun by French Avenue - Extrait - 100 ml",
            concentration="Extrait", size_ml=100)
        extrait_100_b = dict(extrait_100_a, retailer="parfumcity")
        result = expand_catalog([
            edp_100_a, edp_100_b, edp_50_a, edp_50_b,
            extrait_100_a, extrait_100_b])
        products = result["additions"]["products"]
        variants = result["additions"]["variants"]
        self.assertEqual(len(products), 1)
        self.assertEqual(len(variants), 3)
        self.assertEqual(len({v["product_id"] for v in variants}), 1)
        self.assertEqual(len({v["variant_id"] for v in variants}), 3)
