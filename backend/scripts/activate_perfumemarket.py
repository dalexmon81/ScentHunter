"""Provision or verify Perfumemarket without bypassing connector health."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import make_session_factory
from app.models import Store

SLUG = "perfumemarket"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--activate-existing", action="store_true",
                      help="explicitly activate a healthy inactive store")
    mode.add_argument("--verify", action="store_true",
                      help="read-only verification of an active store")
    args = parser.parse_args(argv)

    db = make_session_factory()()
    try:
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
