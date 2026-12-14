"""Oils fix + promozione Shopify Orioudh + hook automazione.

Staging: backend/ come root import (come test_shopify_live).
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # app.* repo root

from backend.app.connectors.shopify_orioudh_live import (  # noqa: E402
    classify_product_type, filter_payload)
from backend.app.connectors.shopify_products import Proposal  # noqa: E402
from backend.app.workers.shopify_promote import (  # noqa: E402
    proposal_record, proposal_valid, shopify_enabled, store_health_reason)

NOW = datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)


def prop(**kw):
    base = dict(retailer="orioudh", variant_id=123,
                title="French Avenue Liquid Brun EDP 100ml",
                vendor="French Avenue", price_eur=Decimal("31.85"),
                available=True, size_ml=100.0, concentration="EDP",
                url="https://orioudh.com/products/liquid-brun?variant=123",
                captured_at=NOW, sku="LB1")
    base.update(kw)
    return Proposal(**base)


class TestOilsFilter(unittest.TestCase):
    def test_oils_plural_excluded(self):
        # regressione dry-run 13 Dec: "Perfume Oils" trapelava
        self.assertEqual(classify_product_type("Perfume Oils"),
                         "excluded_type")
        self.assertEqual(classify_product_type("Oils"), "excluded_type")
        self.assertEqual(classify_product_type("Fragrance Oil"),
                         "excluded_type")
        self.assertEqual(classify_product_type("Attar"), "excluded_type")

    def test_oil_title_excluded_even_if_type_unisex(self):
        self.assertEqual(
            classify_product_type("Unisex", "Amber Perfume Oil 12ml"),
            "excluded_type")

    def test_fragrance_types_still_kept(self):
        for t in ("Unisex", "Men", "Women", "Eau de Parfum"):
            self.assertEqual(classify_product_type(t), "fragrance")

    def test_filter_payload_drops_oils(self):
        payload = {"products": [
            {"product_type": "Perfume Oils", "title": "X Oil"},
            {"product_type": "Unisex", "title": "Liquid Brun EDP 100ml"},
        ]}
        kept, rejected = filter_payload(payload)
        self.assertEqual(len(kept["products"]), 1)
        self.assertEqual(rejected, [(None, "excluded_type")])


class TestPromoteGatePure(unittest.TestCase):
    def test_perfumemarket_health_must_be_clear(self):
        healthy = dict(status="active", quarantined_at=None,
                       consecutive_failures=0, last_connector_error=None)
        self.assertIsNone(store_health_reason(SimpleNamespace(**healthy), "perfumemarket"))
        for change in ({"consecutive_failures": 2, "last_connector_error": "http_429"},
                       {"quarantined_at": NOW}, {"last_connector_error": "http_429"}):
            self.assertEqual(
                store_health_reason(SimpleNamespace(**{**healthy, **change}), "perfumemarket"),
                "connector_health_not_clear")
        self.assertEqual(store_health_reason(SimpleNamespace(**{**healthy, "status": "quarantined"}),
                                             "perfumemarket"), "store_not_active")
        self.assertIsNone(store_health_reason(
            SimpleNamespace(**{**healthy, "last_connector_error": "http_429"}), "orioudh"))

    def test_liquid_brun_proposal_valid(self):
        self.assertIsNone(proposal_valid(prop(), now=NOW))
        rec = proposal_record(prop())
        self.assertEqual(rec["price"], "31.85")
        self.assertTrue(rec["currency_explicit"])
        self.assertEqual(rec["availability"], "in_stock")
        self.assertNotIn("gtin", rec)

    def test_stale_future_and_mismatch_rejected(self):
        self.assertEqual(
            proposal_valid(prop(captured_at=NOW - timedelta(hours=24)),
                           now=NOW), "evidence_stale_or_future")
        self.assertEqual(
            proposal_valid(prop(url="https://orioudh.com/products/x"
                                    "?variant=999"), now=NOW),
            "variant_id_mismatch")
        self.assertEqual(
            proposal_valid(prop(price_eur=Decimal("0")), now=NOW),
            "price_not_positive_eur")
        self.assertEqual(
            proposal_valid(prop(retailer="bplatz"), now=NOW),
            "retailer_not_orioudh")

    def test_opt_in_only(self):
        self.assertFalse(shopify_enabled({}))
        self.assertFalse(shopify_enabled(
            {"SCENTHUNTER_SHOPIFY_ENABLED": "0"}))
        self.assertTrue(shopify_enabled(
            {"SCENTHUNTER_SHOPIFY_ENABLED": "1"}))


class TestAutomationHook(unittest.TestCase):
    def test_hook_disabled_by_default_no_db(self):
        # import del modulo automazione staging (path backend/app/...)
        import importlib.util
        path = (Path(__file__).resolve().parents[1]
                / "app" / "workers" / "automation.py")
        spec = importlib.util.spec_from_file_location("automation_stg", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        os.environ.pop("SCENTHUNTER_SHOPIFY_ENABLED", None)
        # session_factory mai chiamato se disabilitato
        self.assertEqual(
            mod._run_shopify(lambda: 1 / 0, NOW), {"enabled": False})


if __name__ == "__main__":
    unittest.main()
