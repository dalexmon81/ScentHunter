"""Test attivazione Orioudh: decisione pura + workflow sanity."""
import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "activate_orioudh", ROOT / "backend/scripts/activate_orioudh.py")
mod = importlib.util.module_from_spec(spec)
sys.modules["activate_orioudh"] = mod
spec.loader.exec_module(mod)


class DecideTests(unittest.TestCase):
    def test_missing_store_creates(self):
        self.assertEqual(mod.decide(None, False), "create")

    def test_active_is_noop(self):
        self.assertEqual(mod.decide("active", False), "already_active")
        self.assertEqual(mod.decide("active", True), "already_active")

    def test_quarantined_refused_without_confirmation(self):
        self.assertTrue(mod.decide("quarantined", False)
                        .startswith("refused"))
        self.assertTrue(mod.decide("inactive", False)
                        .startswith("refused"))

    def test_quarantined_reactivates_only_confirmed(self):
        self.assertEqual(mod.decide("quarantined", True), "reactivate")

    def test_store_metadata_honest(self):
        self.assertEqual(mod.STORE["slug"], "orioudh")
        self.assertEqual(mod.STORE["domain"], "orioudh.com")
        self.assertEqual(mod.STORE["currency"], "EUR")
        self.assertIsNone(mod.STORE["country"])  # mai inventato


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.yml = (ROOT / ".github/workflows/shopify-orioudh-on.yml") \
            .read_text(encoding="utf-8")

    def test_dispatch_only_and_timeout_5(self):
        self.assertIn("workflow_dispatch", self.yml)
        self.assertIn("timeout-minutes: 5", self.yml)
        self.assertNotIn("schedule:", self.yml)

    def test_store_before_secret(self):
        self.assertLess(self.yml.index("activate_orioudh.py"),
                        self.yml.index("secrets set "
                                       "SCENTHUNTER_SHOPIFY_ENABLED=1"))

    def test_no_stage_flag_restart_intended(self):
        # Senza --stage Fly riavvia: è voluto, il worker deve
        # ripartire col flag. Con --stage resterebbe spento.
        self.assertNotIn("--stage", self.yml)


if __name__ == "__main__":
    unittest.main()
