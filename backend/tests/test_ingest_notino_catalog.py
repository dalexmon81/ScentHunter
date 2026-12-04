from __future__ import annotations

import unittest

from scripts.ingest_notino_catalog import main


class RetiredNotinoFeedImportTests(unittest.TestCase):
    def test_legacy_cj_viv_import_command_is_disabled(self):
        with self.assertRaisesRegex(RuntimeError, "Retired"):
            main()


if __name__ == "__main__":
    unittest.main()
