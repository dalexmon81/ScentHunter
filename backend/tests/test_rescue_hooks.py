"""Fase 1 rescue DB hooks: export shapes + gate fail-closed paths."""
import importlib.util
import sys
import types
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

PATH = Path(__file__).resolve().parents[1] / "scripts" / "coverage_discovery_batch.py"
spec = importlib.util.spec_from_file_location("coverage_discovery_batch", PATH)
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def fake_modules():
    sqlalchemy = types.ModuleType("sqlalchemy")
    sqlalchemy.select = lambda *a, **k: MagicMock()
    app = types.ModuleType("app")
    models = types.ModuleType("app.models")
    for name in ("Brand", "Fragrance", "FragranceAlias", "IngestionRaw",
                 "ProductVariant", "Store"):
        setattr(models, name, MagicMock(name=name))
    return {"sqlalchemy": sqlalchemy, "app": app, "app.models": models}


class FakeSession:
    def __init__(self, *result_sets):
        self.result_sets = list(result_sets)

    def execute(self, _stmt):
        rows = self.result_sets.pop(0)
        return types.SimpleNamespace(all=lambda: rows)


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: sys.modules.get(k) for k in fake_modules()}
        sys.modules.update(fake_modules())

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_pending_row_dict_aliases_and_no_inference(self):
        row = batch._pending_row_dict(
            "sabina-es", uuid.uuid4(), "SKU1", "no_exact_catalog_variant",
            NOW, {"brandName": "Azzaro", "productName": "The Most Wanted",
                  "productUrl": "https://example.test/p", "volumeMl": 100})
        self.assertEqual(row["store"], "sabina-es")
        self.assertEqual(row["brand"], "Azzaro")
        self.assertEqual(row["title"], "The Most Wanted")
        self.assertEqual(row["size_ml"], 100)
        self.assertIsNone(row["concentration"])  # never invented
        self.assertEqual(row["reason"], "no_exact_catalog_variant")

    def test_pending_rows_export(self):
        raw = types.SimpleNamespace(
            id=uuid.uuid4(), external_product_id="SKU1",
            rejection_reason="incomplete_retailer_facts", updated_at=NOW,
            raw_payload={"title": "Liquid Brun Eau de Parfum 100 ml",
                         "brand": "French Avenue",
                         "url": "https://example.test/lb"})
        rows = batch._pending_rows(FakeSession([("easycosmetic-de", raw)]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["store_slug"], "easycosmetic-de")
        self.assertEqual(rows[0]["ingestion_raw_id"], str(raw.id))

    def test_catalog_variants_export_with_aliases(self):
        fid, vid = uuid.uuid4(), uuid.uuid4()
        variant = types.SimpleNamespace(
            id=vid, concentration="Eau de Parfum", size_ml=100)
        fragrance = types.SimpleNamespace(id=fid, name="Liquid Brun")
        brand = types.SimpleNamespace(name="French Avenue")
        session = FakeSession(
            [(fid, "Liquid Brun Intense")],
            [(variant, fragrance, brand)])
        variants = batch._catalog_variants(session)
        self.assertEqual(variants, [{
            "id": str(vid), "brand": "French Avenue",
            "name": "Liquid Brun", "aliases": ["Liquid Brun Intense"],
            "concentration": "Eau de Parfum", "size_ml": 100}])

    def test_evidence_freshness_24h(self):
        self.assertTrue(batch._evidence_fresh(NOW - timedelta(hours=23), NOW))
        self.assertFalse(batch._evidence_fresh(NOW - timedelta(hours=24), NOW))
        self.assertFalse(batch._evidence_fresh(None, NOW))
        self.assertFalse(batch._evidence_fresh("not-a-date", NOW))
        self.assertTrue(batch._evidence_fresh(
            (NOW - timedelta(hours=1)).isoformat(), NOW))

    def test_gate_record_only_explicit_enrichment(self):
        row = {"brand": "Azzaro", "title": "The Most Wanted Intense",
               "url": "https://example.test/a", "external_product_id": "S1",
               "_payload": {"price": "54.10", "currency_explicit": True}}
        record = batch._gate_record(
            row, {"concentration": "edp", "size_ml": 50})
        self.assertEqual(record["concentration"], "edp")
        self.assertEqual(record["size_ml"], 50)
        self.assertEqual(record["price"], "54.10")  # stored, untouched

    def test_gate_fail_closed_before_db(self):
        proposal = {"status": "propose", "variant_id": str(uuid.uuid4())}
        fresh = {"store_slug": "sabina-es",
                 "ingestion_raw_id": str(uuid.uuid4()),
                 "updated_at": datetime.now(timezone.utc).isoformat()}
        # non-fixed retailer (Deloox/Bplatz/Notino never via rescue)
        self.assertFalse(batch.canonical_matching_gate(
            None, {**fresh, "store_slug": "deloox-de"}, proposal))
        # stale evidence: promote would fake captured_at freshness
        stale = {**fresh, "updated_at": (
            datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()}
        self.assertFalse(batch.canonical_matching_gate(None, stale, proposal))
        # non-proposal / missing variant
        self.assertFalse(batch.canonical_matching_gate(
            None, fresh, {"status": "pending", "variant_id": None}))
        self.assertFalse(batch.canonical_matching_gate(
            None, fresh, {"status": "propose", "variant_id": "nope"}))

    def test_hooks_exist_for_automation(self):
        for name in ("_pending_rows", "_catalog_variants",
                     "canonical_matching_gate"):
            self.assertTrue(hasattr(batch, name), name)


if __name__ == "__main__":
    unittest.main()
