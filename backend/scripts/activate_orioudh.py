"""Attivazione esplicita store Orioudh per Shopify Piano B.

Passo separato e deliberato (decisione Piero 2026-12-13, Piano B ora):
crea lo store 'orioudh' active se manca, no-op se già active, RIFIUTA
di riattivare uno store non-active (quarantined/inactive) senza flag
esplicito --confirmed-reactivate: la guardia anti-riattivazione del
seed deploy resta intatta, qui l'operatore dichiara.

Metadati onesti: slug orioudh (quello che shopify_promote richiede),
domain orioudh.com, currency EUR (evidenza valuta-store datata
2026-12-13), country None (non verificato, mai inventato).
Spedizione non censita: totale null a valle.

Uso (sulla macchina Fly, via workflow shopify-orioudh-on):
    python scripts/activate_orioudh.py [--confirmed-reactivate] [--dry-run]
Stampa ORIOUDH_STORE=<created|already_active|reactivated|refused:...>
Exit 0 solo se lo store risulta active a fine run (o dry-run coerente).
"""
from __future__ import annotations

import argparse
import sys

STORE = {
    "name": "Orioudh",
    "slug": "orioudh",
    "domain": "orioudh.com",
    "country": None,
    "currency": "EUR",
    "status": "active",
}


def decide(existing_status: str | None, confirmed_reactivate: bool) -> str:
    """Decisione pura: cosa fare dato lo stato attuale dello store."""
    if existing_status is None:
        return "create"
    if existing_status == "active":
        return "already_active"
    if confirmed_reactivate:
        return "reactivate"
    return f"refused:status={existing_status}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmed-reactivate", action="store_true",
                        help="riattiva anche se quarantined/inactive "
                             "(dichiarazione esplicita operatore)")
    parser.add_argument("--dry-run", action="store_true",
                        help="decidi e stampa, nessuna scrittura DB")
    args = parser.parse_args(argv)

    from sqlalchemy import select

    from app.db import make_session_factory
    from app.models import Store

    factory = make_session_factory()
    with factory() as session:
        store = session.scalar(
            select(Store).where(Store.slug == STORE["slug"]))
        action = decide(store.status if store else None,
                        args.confirmed_reactivate)
        if action.startswith("refused"):
            print(f"ORIOUDH_STORE={action}", file=sys.stderr)
            print("Store non-active: riattivazione solo con "
                  "--confirmed-reactivate dopo verifica connettore.",
                  file=sys.stderr)
            return 1
        if args.dry_run:
            print(f"ORIOUDH_STORE=dry_run:{action}")
            return 0
        if action == "create":
            session.add(Store(**STORE))
            session.commit()
            print("ORIOUDH_STORE=created")
        elif action == "reactivate":
            store.status = "active"
            store.consecutive_failures = 0
            store.quarantined_at = None
            session.commit()
            print("ORIOUDH_STORE=reactivated")
        else:
            print("ORIOUDH_STORE=already_active")
        # Verifica finale: mai dichiarare attivo senza rilettura.
        check = session.scalar(
            select(Store).where(Store.slug == STORE["slug"]))
        if check is None or check.status != "active":
            print("ORIOUDH_STORE=verify_failed", file=sys.stderr)
            return 1
        print("ORIOUDH_STORE_VERIFIED=active")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
