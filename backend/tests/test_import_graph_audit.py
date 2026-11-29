from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.audit_python_import_graph import build_import_graph


class ImportGraphAuditTests(unittest.TestCase):
    def test_records_absolute_and_relative_local_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "__init__.py").write_text("from .catalog import normalize\n", encoding="utf-8")
            (root / "app" / "catalog.py").write_text("def normalize(value): return value\n", encoding="utf-8")
            (root / "workers.py").write_text("from app.catalog import normalize\n", encoding="utf-8")
            graph = build_import_graph(root)
        self.assertEqual(graph["syntax_errors"], [])
        self.assertEqual(graph["unresolved_relative_imports"], [])
        self.assertEqual(graph["modules"]["app"]["imports"][0]["module"], "app.catalog")
        self.assertEqual(graph["modules"]["workers"]["imports"][0]["module"], "app.catalog")

    def test_resolves_backend_prefixed_legacy_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "backend"
            root.mkdir()
            (root / "catalog_engine.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "legacy.py").write_text("from backend.catalog_engine import VALUE\n", encoding="utf-8")
            graph = build_import_graph(root)
        imports = graph["modules"]["legacy"]["imports"]
        self.assertIn("catalog_engine", [item["module"] for item in imports])

    def test_reports_python_syntax_errors_without_importing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
            graph = build_import_graph(root)
        self.assertEqual(graph["module_count"], 1)
        self.assertEqual(graph["syntax_errors"][0]["file"], "broken.py")


    def test_reports_static_import_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "alpha.py").write_text("import beta\n", encoding="utf-8")
            (root / "beta.py").write_text("from alpha import VALUE\n", encoding="utf-8")
            graph = build_import_graph(root)
        self.assertEqual(graph["import_cycles"], [["alpha", "beta"]])

    def test_does_not_report_acyclic_imports_as_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "beta.py").write_text("import alpha\n", encoding="utf-8")
            graph = build_import_graph(root)
        self.assertEqual(graph["import_cycles"], [])


    def test_reports_missing_relative_import_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "pkg" / "worker.py").write_text(
                "from .runtime import start\\n", encoding="utf-8"
            )
            graph = build_import_graph(root)
        self.assertEqual(
            graph["unresolved_relative_imports"],
            [{"file": "pkg/worker.py", "line": 1, "module": "pkg.runtime"}],
        )


if __name__ == "__main__":
    unittest.main()
