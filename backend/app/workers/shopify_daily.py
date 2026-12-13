"""Worker giornaliero Shopify (Orioudh prima): 1x/giorno, propose-only.

Integrazione: il ciclo automazione chiama run_shopify_daily con stato
persistito (dict in automation_state), fetch_page reale e gate di
promozione iniettato. Senza gate = dry-run con conteggi, nessun finto
successo. Kill switch: enabled=False in config o
SCENTHUNTER_SHOPIFY_ENABLED=0 (letto dal chiamante, passato come enabled).
Spedizione Orioudh non censita: shipping=None, totale=None, mai inventato.
Freshness: captured_at del fetch; intervallo >=20h e <24h tiene le
offerte dentro il gate 24h se il ciclo giornaliero non salta.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

try:  # produzione Fly: cwd/PYTHONPATH=/app/backend, root import = app.*
    from app.connectors.shopify_orioudh_live import (
        collect_catalog, dated_check_valid)
    from app.connectors.shopify_products import MIN_INTERVAL
except ImportError:  # test/staging da root repo: backend.app.*
    from backend.app.connectors.shopify_orioudh_live import (
        collect_catalog, dated_check_valid)
    from backend.app.connectors.shopify_products import MIN_INTERVAL


def run_shopify_daily(*, retailer, enabled, state, fetch_page,
                      currency_evidence, robots_checked_at,
                      terms_checked_at, promote=None, now=None,
                      max_pages=20, delay_s=2.0, sleep=lambda s: None,
                      collect=None):
    """state: dict mutabile persistito {last_fetch_at, cooldown_until}
    (datetime tz-aware o None). Ritorna ledger dict per automation_state."""
    now = now or datetime.now(timezone.utc)
    ledger = {"retailer": retailer, "ran_at": now.isoformat(),
              "proposals": 0, "promoted": 0, "rejected": 0,
              "complete": False, "dry_run": promote is None,
              "shipping": None, "total": None, "skipped": None}
    if not enabled:
        ledger["skipped"] = "disabled"; return ledger
    if not (dated_check_valid(robots_checked_at, now)
            and dated_check_valid(terms_checked_at, now)):
        ledger["skipped"] = "robots_terms_missing_or_expired"; return ledger
    cooldown = state.get("cooldown_until")
    if cooldown and now < cooldown:
        ledger["skipped"] = "cooldown"; return ledger
    last = state.get("last_fetch_at")
    if last and now - last < MIN_INTERVAL:
        ledger["skipped"] = "too_soon_1x_day"; return ledger

    # collect iniettata per retailer con connettore proprio
    # (Perfumemarket: filtro product_type=Perfume esatto, GTIN-first);
    # default = percorso Orioudh invariato. Stessa firma e stesso
    # CollectionResult (proposals/rejected/pages/complete/cooldown).
    result = (collect or collect_catalog)(
        fetch_page, retailer, captured_at=now,
        currency_evidence=currency_evidence, max_pages=max_pages,
        delay_s=delay_s, sleep=sleep, now=now)
    ledger.update(proposals=len(result.proposals),
                  rejected=len(result.rejected),
                  pages_fetched=result.pages_fetched,
                  products_seen=result.products_seen,
                  complete=result.complete,
                  stop_reason=result.stop_reason)
    if result.cooldown_until:
        state["cooldown_until"] = result.cooldown_until
        ledger["skipped"] = result.stop_reason
        return ledger
    if result.stop_reason and not result.proposals:
        ledger["skipped"] = result.stop_reason
        return ledger
    # last_fetch solo se catalogo raccolto (anche troncato: riprovare
    # subito violerebbe 1x/giorno; troncato va segnalato, non ritentato)
    state["last_fetch_at"] = now
    if promote is not None:
        for prop in result.proposals:
            try:
                if promote(prop):
                    ledger["promoted"] += 1
            except Exception:
                ledger["promote_errors"] = ledger.get("promote_errors", 0) + 1
    return ledger
