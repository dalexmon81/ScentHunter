"""Regressione 2026-12-13: Orioudh attivato (workflow success 06:56 CET,
store active, SHOPIFY_ENABLED=1) ma 0 offerte dopo il primo ciclo.

Causa: shopify_daily/shopify_orioudh_live importavano ``backend.app.*``;
in produzione Fly cwd e PYTHONPATH sono /app/backend (root import
``app.*``, come postgres_worker/automation), quindi l'import sollevava
ModuleNotFoundError, ingoiato da automation._run_shopify. I test da
root repo non lo vedevano perche' inseriscono la root in sys.path.

Questo test importa i moduli in un subprocess con path stile
produzione: solo backend/ in sys.path, niente root repo.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


class TestShopifyProdImport(unittest.TestCase):
    def test_imports_with_backend_only_on_path(self):
        code = (
            "from app.workers.shopify_daily import run_shopify_daily\n"
            "from app.connectors.shopify_orioudh_live import collect_catalog\n"
            "from app.workers.shopify_promote import shopify_enabled\n"
            "print('ok')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(BACKEND)
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(BACKEND), env=env,
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
