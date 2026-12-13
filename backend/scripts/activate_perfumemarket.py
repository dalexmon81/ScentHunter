"""Activate Perfumemarket store (idempotent) with ledger, mirroring activate_orioudh.py."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import make_session_factory
from app.models import Store

SLUG = "perfumemarket"


def main() -> int:
    db = make_session_factory()()
    try:
        store = db.query(Store).filter(Store.slug == SLUG).first()
        created = store is None
        before = None if created else {"status": store.status, "is_active": store.status == "active"}
        if created:
            store = Store(slug=SLUG, name="Perfumemarket", domain="perfumemarket.eu", country="FR", currency="EUR", status="active")
            db.add(store)
        else:
            store.name = store.name or "Perfumemarket"
            store.domain = store.domain or "perfumemarket.eu"
            store.country = store.country or "FR"
            store.currency = store.currency or "EUR"
            store.status = "active"
        db.commit()
        db.refresh(store)
        ledger = {"slug": store.slug, "name": store.name, "domain": store.domain, "created": created, "before": before, "after": {"status": store.status, "is_active": store.status == "active"}}
        print("LEDGER " + json.dumps(ledger, ensure_ascii=False))
        return 0 if store.status == "active" else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
