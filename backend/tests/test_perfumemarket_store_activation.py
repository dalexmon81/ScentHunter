from datetime import datetime
import json
import urllib.error

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.connectors.legacy_scrapers import STORE_SLUGS
from app.connectors.perfumemarket_shopify import HOST
from app.connectors.retailer_activation import SPECS
from app.models import Base, Store
from app.workers.automation import SHOPIFY_RETAILERS, _run_shopify_retailer
from scripts import activate_perfumemarket


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE automation_ledger (id INTEGER PRIMARY KEY, "
            "kind TEXT NOT NULL, detail JSON NOT NULL)"
        )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(activate_perfumemarket, "make_session_factory", lambda: factory)
    yield factory
    engine.dispose()


def test_missing_store_created_once_and_matches_registry(sessions, monkeypatch):
    monkeypatch.delenv("SCENTHUNTER_SHOPIFY_ENABLED", raising=False)
    monkeypatch.delenv("SCENTHUNTER_PERFUMEMARKET_ENABLED", raising=False)
    with sessions.begin() as session:
        session.add_all([
            Store(slug="notino-fr", name="Notino", currency="EUR", status="inactive"),
            Store(slug="deloox-be", name="Deloox", currency="EUR", status="quarantined"),
        ])
    assert activate_perfumemarket.main(["--activate-existing"]) == 0
    assert activate_perfumemarket.main(["--activate-existing"]) == 0
    with sessions() as session:
        stores = {store.slug: store for store in session.scalars(select(Store))}
        store = stores["perfumemarket"]
        assert store.status == "active"
        assert store.domain == HOST == SHOPIFY_RETAILERS[store.slug][0]
        assert store.domain in SPECS[store.slug].hosts
        assert STORE_SLUGS[store.slug] == store.slug
        assert stores["notino-fr"].status == "inactive"
        assert stores["deloox-be"].status == "quarantined"
        assert len(stores) == 3
    # Provisioning does not itself enable the separate Shopify worker.
    assert _run_shopify_retailer(lambda: 1 / 0, datetime.now(), "perfumemarket") == {
        "retailer": "perfumemarket", "skipped": "retailer_not_enabled"
    }


@pytest.mark.parametrize("status,marker,failures,error", [
    ("quarantined", None, 0, None),
    ("inactive", datetime(2026, 12, 1), 0, None),
    ("inactive", None, 5, None),
    ("inactive", None, 0, "failure"),
    ("other", None, 0, None),
])
def test_unhealthy_or_quarantined_store_is_not_reactivated(
    sessions, status, marker, failures, error, capsys
):
    with sessions.begin() as session:
        session.add(Store(
            slug="perfumemarket", name="Existing", domain="existing.example",
            currency="EUR", status=status, consecutive_failures=failures,
            last_connector_error=error, quarantined_at=marker,
        ))
    for _ in range(2):
        assert activate_perfumemarket.main(["--activate-existing"]) == 1
    assert "Refusing activation" in capsys.readouterr().err
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert (store.status, store.name, store.domain) == (status, "Existing", "existing.example")
        assert (store.consecutive_failures, store.last_connector_error, store.quarantined_at) == (
            failures, error, marker
        )


def test_inactive_requires_explicit_opt_in_and_activation_is_idempotent(sessions):
    with sessions.begin() as session:
        session.add(Store(
            slug="perfumemarket", name="Existing", domain="existing.example",
            currency="EUR", status="inactive", consecutive_failures=0,
        ))
    assert activate_perfumemarket.main([]) == 1
    assert activate_perfumemarket.main(["--activate-existing"]) == 0
    assert activate_perfumemarket.main(["--activate-existing"]) == 0
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert (store.status, store.name, store.domain) == ("active", "Existing", "existing.example")
        assert (store.consecutive_failures, store.last_connector_error, store.quarantined_at) == (0, None, None)


def test_existing_active_store_preserves_metadata_and_health(sessions):
    with sessions.begin() as session:
        session.add(Store(
            slug="perfumemarket", name="Existing", domain=None, country=None,
            currency="EUR", status="active", consecutive_failures=2,
            last_connector_error="failure",
        ))
    assert activate_perfumemarket.main(["--activate-existing"]) == 0
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert (store.name, store.domain, store.country, store.status) == ("Existing", None, None, "active")
        assert (store.consecutive_failures, store.last_connector_error) == (2, "failure")


@pytest.mark.parametrize("status,marker,expected", [
    (None, None, 1),
    ("active", None, 0),
    ("inactive", None, 1),
    ("quarantined", None, 1),
    ("active", datetime(2026, 12, 1), 1),
])
def test_verify_is_read_only_and_fails_closed(sessions, status, marker, expected):
    if status is not None:
        with sessions.begin() as session:
            session.add(Store(
                slug="perfumemarket", name="Existing", currency="EUR",
                status=status, quarantined_at=marker,
            ))
    statements = []
    engine = sessions.kw["bind"]

    def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement.strip().upper())

    event.listen(engine, "before_cursor_execute", record_statement)
    try:
        assert activate_perfumemarket.main(["--verify"]) == expected
    finally:
        event.remove(engine, "before_cursor_execute", record_statement)
    assert statements
    assert all(statement.startswith("SELECT") for statement in statements)
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert (None if store is None else store.status) == status


def _quarantine(sessions):
    with sessions.begin() as session:
        session.add_all([
            Store(slug="perfumemarket", name="Perfumemarket", currency="EUR",
                  status="quarantined", quarantined_at=datetime(2026, 12, 1),
                  consecutive_failures=5, last_connector_error="blocked"),
            Store(slug="bplatz", name="Bplatz", currency="EUR",
                  status="quarantined", consecutive_failures=5),
        ])


@pytest.mark.parametrize("response", [
    b'{"products":[]}', b'{"products":[{}]}', b'invalid json',
])
def test_clear_quarantine_refuses_bad_shopify_response(sessions, monkeypatch, response):
    _quarantine(sessions)

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return response

    class Opener:
        def open(self, request, timeout):
            return Response()

    monkeypatch.setattr(activate_perfumemarket.urllib.request, "build_opener",
                        lambda *args: Opener())
    assert activate_perfumemarket.main(["--clear-quarantine", "--operator", "tester"]) == 1
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert store.status == "quarantined"
        assert store.quarantined_at == datetime(2026, 12, 1)
        assert session.execute(text("SELECT count(*) FROM automation_ledger")).scalar() == 0


def test_clear_quarantine_refuses_failed_fetch(sessions, monkeypatch):
    _quarantine(sessions)
    def fail():
        raise urllib.error.URLError("unavailable")
    monkeypatch.setattr(activate_perfumemarket, "_probe_shopify", fail)
    assert activate_perfumemarket.main(["--clear-quarantine", "--operator", "tester"]) == 1
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert store.status == "quarantined"
        assert store.consecutive_failures == 5


def test_clear_quarantine_after_live_probe_is_audited_and_idempotent(sessions, monkeypatch):
    _quarantine(sessions)
    calls = []

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return b'{"products":[{"id":123}]}'

    class Opener:
        def open(self, request, timeout):
            calls.append((request.full_url, timeout))
            return Response()

    monkeypatch.setattr(activate_perfumemarket.urllib.request, "build_opener",
                        lambda *args: Opener())
    assert activate_perfumemarket.main(["--activate-existing"]) == 1
    assert activate_perfumemarket.main(["--clear-quarantine", "--operator", "tester"]) == 0
    assert activate_perfumemarket.main(["--clear-quarantine", "--operator", "tester"]) == 0
    assert calls == [(activate_perfumemarket.PROBE_URL, 15)]
    with sessions() as session:
        stores = {store.slug: store for store in session.scalars(select(Store))}
        store = stores["perfumemarket"]
        assert (store.status, store.quarantined_at, store.consecutive_failures,
                store.last_connector_error) == ("active", None, 0, None)
        assert stores["bplatz"].status == "quarantined"
        entries = session.execute(text("SELECT kind, detail FROM automation_ledger")).all()
        assert len(entries) == 1
        detail = json.loads(entries[0].detail)
        assert entries[0].kind == "connector_reinstatement"
        assert detail["operator"] == "tester"
        assert detail["reason"] == "manual_quarantine_clear_after_shopify_probe"
        assert detail["before"]["last_connector_error"] == "blocked"
        assert detail["products"] == 1


def test_clear_rolls_back_if_ledger_write_fails(sessions, monkeypatch):
    _quarantine(sessions)
    monkeypatch.setattr(activate_perfumemarket, "_probe_shopify", lambda: 1)
    with sessions.kw["bind"].begin() as conn:
        conn.exec_driver_sql("DROP TABLE automation_ledger")
    with pytest.raises(OperationalError):
        activate_perfumemarket.main(["--clear-quarantine", "--operator", "tester"])
    with sessions() as session:
        store = session.scalar(select(Store).where(Store.slug == "perfumemarket"))
        assert store.status == "quarantined"
        assert store.quarantined_at == datetime(2026, 12, 1)
        assert store.consecutive_failures == 5
