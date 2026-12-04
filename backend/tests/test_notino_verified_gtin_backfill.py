"""The former CJ/VIV-based Notino GTIN backfill is disabled."""

from pathlib import Path


def test_notino_gtin_feed_backfill_is_explicitly_retired():
    backend = Path(__file__).resolve().parents[1]
    source = (backend / "scripts" / "backfill_notino_verified_gtin.py").read_text()
    assert "Retired CJ/VIV-based Notino GTIN backfill" in source
    assert "Notino CJ/VIV GTIN backfill is disabled" in source
    assert "NotinoAffiliateFeedConnector" not in source
    assert "backfill_verified_notino_gtins" not in source


def test_legacy_gtin_backfill_has_no_database_write_or_feed_import_path():
    backend = Path(__file__).resolve().parents[1]
    source = (backend / "scripts" / "backfill_notino_verified_gtin.py").read_text()
    assert "from app.db import make_engine" not in source
    assert "session.commit()" not in source
    assert "fetch_products_by_ids" not in source
