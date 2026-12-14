"""Provision or verify Perfumemarket without bypassing connector health."""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy import JSON, bindparam, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import make_session_factory
from app.monitoring.connector_health import reinstate_connector
from app.models import Store

SLUG = "perfumemarket"
PROBE_URL = "https://perfumemarket.eu/products.json?limit=1&page=1"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_shopify():
    request = urllib.request.Request(PROBE_URL, headers={
        "User-Agent": "ScentHunter/1.0 (+https://scenthunter.fly.dev; price-comparison)",
        "Accept": "application/json",
    })
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(request, timeout=15) as response:
        if response.status != 200:
            raise RuntimeError(f"Shopify probe returned HTTP {response.status}")
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise RuntimeError("Shopify probe response too large")
    try:
        payload = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError("Shopify probe returned invalid JSON") from exc
    products = payload.get("products") if isinstance(payload, dict) else None
    if not isinstance(products, list) or not products or not isinstance(products[0], dict) or not products[0].get("id"):
        raise RuntimeError("Shopify probe returned no valid products")
    return len(products)


def _clear_quarantine(db, operator):
    store = db.query(Store).filter(Store.slug == SLUG).first()
    if store is None:
        raise RuntimeError("Cannot clear quarantine: store missing")
    if store.status == "active" and store.quarantined_at is None:
        return False
    if store.status != "quarantined":
        raise RuntimeError("Cannot clear quarantine: inconsistent store status")
    db.rollback()
    try:
        products = _probe_shopify()
    except (OSError, urllib.error.URLError, RuntimeError) as exc:
        raise RuntimeError(f"Shopify health probe failed: {exc}") from exc
    if not isinstance(products, int) or isinstance(products, bool) or products < 1:
        raise RuntimeError("Shopify health probe returned no products")
    store = db.query(Store).filter(Store.slug == SLUG).with_for_update().first()
    if store is None:
        raise RuntimeError("Cannot clear quarantine: store disappeared")
    if store.status == "active" and store.quarantined_at is None:
        return False
    if store.status != "quarantined":
        raise RuntimeError("Cannot clear quarantine: store status changed")
    before = {
        "status": store.status,
        "quarantined_at": store.quarantined_at.isoformat() if store.quarantined_at else None,
        "consecutive_failures": store.consecutive_failures,
        "last_connector_error": store.last_connector_error,
    }
    reinstate_connector(db, store_id=store.id, confirmed=True)
    detail = {
        "retailer": SLUG, "operator": operator,
        "reason": "manual_quarantine_clear_after_shopify_probe",
        "probe_url": PROBE_URL, "products": products, "before": before,
        "after": {"status": "active", "quarantined_at": None},
    }
    db.execute(text(
        "INSERT INTO automation_ledger (kind, detail) VALUES (:kind, :detail)"
    ).bindparams(bindparam("detail", type_=JSON)),
        {"kind": "connector_reinstatement", "detail": detail})
    db.commit()
    print("LEDGER " + json.dumps(detail, ensure_ascii=False))
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--activate-existing", action="store_true",
                      help="explicitly activate a healthy inactive store")
    mode.add_argument("--verify", action="store_true",
                      help="read-only verification of an active store")
    mode.add_argument("--clear-quarantine", action="store_true",
                      help="explicitly reinstate a quarantined store after a live Shopify probe")
    parser.add_argument("--operator", help="GitHub actor authorizing quarantine recovery")
    args = parser.parse_args(argv)
    if args.clear_quarantine and (
        not args.operator or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", args.operator)
    ):
        parser.error("--clear-quarantine requires a valid --operator")

    db = make_session_factory()()
    try:
        if args.clear_quarantine:
            try:
                _clear_quarantine(db, args.operator)
            except RuntimeError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            return 0
        query = db.query(Store).filter(Store.slug == SLUG)
        store = (query if args.verify else query.with_for_update()).first()
        created = store is None
        before = None if created else {"status": store.status, "is_active": store.status == "active"}
        if args.verify:
            if created or store.status != "active" or store.quarantined_at is not None:
                print(f"Verification failed for {SLUG}: store missing or not safely active", file=sys.stderr)
                return 1
            print("LEDGER " + json.dumps({"slug": store.slug, "verified": True, "status": store.status}))
            return 0
        if not created and store.quarantined_at is not None:
            print(f"Refusing activation of {SLUG}: quarantine marker present", file=sys.stderr)
            return 1
        if not created and store.status != "active" and (
            store.status != "inactive" or not args.activate_existing
            or store.consecutive_failures != 0 or store.last_connector_error is not None
        ):
            print(
                f"Refusing activation of {SLUG}: status={store.status}, "
                "explicit opt-in and clean connector health required",
                file=sys.stderr,
            )
            return 1
        if created:
            store = Store(slug=SLUG, name="Perfumemarket", domain="perfumemarket.eu", country="FR", currency="EUR", status="active")
            db.add(store)
        elif store.status == "inactive":
            store.status = "active"
        if created or before["status"] == "inactive":
            db.commit()
            db.refresh(store)
        ledger = {"slug": store.slug, "name": store.name, "domain": store.domain, "created": created, "before": before, "after": {"status": store.status, "is_active": store.status == "active"}}
        print("LEDGER " + json.dumps(ledger, ensure_ascii=False))
        return 0 if store.status == "active" else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
