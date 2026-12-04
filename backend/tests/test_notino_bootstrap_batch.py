"""The retired Notino CJ/VIV bootstrap must never be run again."""

from pathlib import Path


def test_legacy_bootstrap_is_explicitly_disabled():
    backend = Path(__file__).resolve().parents[1]
    source = (backend / "scripts" / "bootstrap_notino_postgres.py").read_text()
    assert "Retired legacy Notino CJ/VIV bootstrap" in source
    assert "Notino CJ/VIV bootstrap is disabled" in source
    assert "Notino public-storefront catalog worker" in source


def test_legacy_bootstrap_cannot_import_or_invoke_the_feed_connector():
    backend = Path(__file__).resolve().parents[1]
    source = (backend / "scripts" / "bootstrap_notino_postgres.py").read_text()
    assert "NotinoAffiliateFeedConnector" not in source
    assert "backfill_verified_notino_gtins" not in source
    assert "session.commit()" not in source
