import json, pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.connectors.retailer_activation import *

ROOT = pathlib.Path(__file__).resolve().parents[2]

class T(unittest.TestCase):
    def test_all_disabled_by_default(self):
        cfg=json.loads((ROOT/"config/retailers_fase3_4.example.json").read_text())
        self.assertTrue(all(not r["enabled"] for r in cfg["retailers"]))
        self.assertEqual({r["store_slug"] for r in cfg["retailers"]}, set(SPECS))
    def test_no_activation_without_proof(self):
        for slug in SPECS:
            self.assertFalse(can_activate(slug, ActivationEvidence()))
    def test_activation_only_with_all_gates(self):
        ev=ActivationEvidence("feed","2026-12-12","2026-12-12",3,shipping_unverified_declared=True)
        self.assertTrue(can_activate("orioudh",ev))
        ev.rate_limit_seconds=0.5
        self.assertIn("rate_limit_too_fast",activation_blockers("orioudh",ev))
    def test_host_allowlist_and_variant(self):
        self.assertEqual(validate_product_url("orioudh","https://orioudh.com/products/x?variant=1"),[])
        self.assertIn("variant_id_required",validate_product_url("parfumcity-nl","https://www.parfumcity.nl/products/x"))
        self.assertIn("host_not_allowlisted",validate_product_url("perfumemarket","https://perfumemarket.nl.evil.example/x"))
        self.assertIn("not_https",validate_product_url("perfumemarket","http://perfumemarket.eu/x"))
    def test_availability_conflict_not_publishable(self):
        self.assertIsNone(availability_gate(["in_stock","out_of_stock"]))  # caso Orioudh
        self.assertEqual(availability_gate(["in_stock","in_stock"]),"in_stock")
    def test_shipping_census_all_unverified(self):
        c=json.loads((ROOT/"config/shipping_census_fase3_4.json").read_text())
        for slug,r in c["retailers"].items():
            self.assertEqual(r["status"],"unverified"); self.assertEqual(r["costs"],{})
if __name__=="__main__": unittest.main()
