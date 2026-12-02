"""Unit tests for stable Bplatz retailer identity in the verified-GTIN backfill."""

from scripts.backfill_bplatz_verified_gtin import _retailer_product_id


def test_prefers_existing_external_product_id():
    assert _retailer_product_id("bplatz-123", {
        "external_product_id": "other-123",
        "sku": "SKU-123",
        "gtin": "4006381333931",
    }) == "bplatz-123"


def test_uses_payload_external_id_when_raw_row_has_none():
    assert _retailer_product_id(None, {
        "external_product_id": "bplatz-456",
        "sku": "SKU-456",
        "gtin": "4006381333931",
    }) == "bplatz-456"


def test_uses_sku_before_product_url():
    assert _retailer_product_id(None, {
        "sku": "SKU-789",
        "product_url": "https://en.bplatz.de/products/789",
        "gtin": "4006381333931",
    }) == "SKU-789"


def test_uses_product_url_when_no_retailer_id_or_sku_exists():
    assert _retailer_product_id(None, {
        "product_url": "https://en.bplatz.de/products/789",
        "gtin": "4006381333931",
    }) == "https://en.bplatz.de/products/789"


def test_uses_url_as_last_stable_identity_fallback():
    assert _retailer_product_id(None, {
        "url": "https://en.bplatz.de/products/789",
        "gtin": "4006381333931",
    }) == "https://en.bplatz.de/products/789"


def test_never_uses_gtin_as_retailer_identity():
    assert _retailer_product_id(None, {
        "gtin": "4006381333931",
        "gtin13": "4006381333931",
    }) is None
