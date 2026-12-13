"""Regressione 2026-12-13 11:30 CET: Perfumemarket attivo ma 0 offerte
(nessun worker lo eseguiva: automation lanciava solo Orioudh e il flag
SCENTHUNTER_PERFUMEMARKET_ENABLED non era letto da nessuno) e doppioni
live in search/status (offer_dedupe esisteva ma senza chiamanti)."""
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from backend.app.connectors.perfumemarket_shopify import Proposal
from backend.app.workers.shopify_daily import run_shopify_daily
from backend.app.workers.shopify_promote import (
    proposal_record, proposal_valid)

NOW = datetime(2026, 12, 13, 10, 30, tzinfo=timezone.utc)


def _pm_proposal(**kw):
    base = dict(
        retailer="perfumemarket", variant_id=123,
        title="French Avenue Liquid Brun Eau de Parfum 100ml",
        vendor="French Avenue", price_eur=Decimal("30.99"),
        available=True, size_ml=100.0, concentration="Eau de Parfum",
        url="https://perfumemarket.eu/products/"
            "french-avenue-liquid-brun-100ml-edp-men?variant=123",
        captured_at=NOW, gtin="6290360375694", sku="6290360375694")
    base.update(kw)
    return Proposal(**base)


def test_proposal_valid_perfumemarket_gates():
    prop = _pm_proposal()
    assert proposal_valid(prop, now=NOW, retailer="perfumemarket",
                          host="perfumemarket.eu") is None
    # default Orioudh invariato: proposta Perfumemarket rifiutata li'
    assert proposal_valid(prop, now=NOW) == "retailer_not_orioudh"
    bad_host = _pm_proposal(
        url="https://evil.example/products/x?variant=123")
    assert proposal_valid(bad_host, now=NOW, retailer="perfumemarket",
                          host="perfumemarket.eu") == \
        "url_host_not_allowlisted"


def test_proposal_record_identity_and_gtin():
    prop = _pm_proposal()
    record = proposal_record(prop, source="perfumemarket_shopify_products")
    # identita' = URL variante, stesso schema ingestion legacy Shopify:
    # niente seconda riga offerta per lo stesso listing
    assert record["external_product_id"] == prop.url
    assert record["gtin"] == "6290360375694"
    assert record["source"] == "perfumemarket_shopify_products"
    assert record["currency_explicit"] is True


def _automation():
    import importlib.util
    path = ROOT / "backend" / "app" / "workers" / "automation.py"
    spec = importlib.util.spec_from_file_location("automation_pm", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_automation_wires_perfumemarket_with_own_opt_in():
    mod = _automation()
    assert set(mod.SHOPIFY_RETAILERS) == {"orioudh", "perfumemarket"}
    host, state_key, env_opt_in, collect = \
        mod.SHOPIFY_RETAILERS["perfumemarket"]
    assert host == "perfumemarket.eu"
    assert state_key == "shopify_perfumemarket_state"
    assert env_opt_in == "SCENTHUNTER_PERFUMEMARKET_ENABLED"
    assert collect is not None
    # senza opt-in dedicato: skipped onesto, DB mai toccato
    os.environ.pop("SCENTHUNTER_PERFUMEMARKET_ENABLED", None)
    out = mod._run_shopify_retailer(lambda: 1 / 0, NOW, "perfumemarket")
    assert out == {"retailer": "perfumemarket",
                   "skipped": "retailer_not_enabled"}


def test_perfumemarket_collect_adapter_perfume_only_gtin():
    mod = _automation()
    payload = {"products": [
        {"title": "French Avenue Liquid Brun Eau de Parfum 100ml",
         "vendor": "French Avenue",
         "handle": "french-avenue-liquid-brun-100ml-edp-men",
         "product_type": "Perfume",
         "variants": [{"id": 123, "title": "100 ml", "price": "30.99",
                       "available": True, "sku": "6290360375694"}]},
        {"title": "Crema viso", "vendor": "X", "handle": "crema",
         "product_type": "Skincare",
         "variants": [{"id": 124, "title": "50 ml", "price": "9.99",
                       "available": True, "sku": "6290360375694"}]},
    ]}
    result = mod._perfumemarket_collect(
        lambda page: (200, payload), "perfumemarket",
        captured_at=NOW, currency_evidence=None, max_pages=20,
        delay_s=2.0, sleep=lambda s: None, now=NOW)
    assert result.complete
    assert len(result.proposals) == 1
    assert result.proposals[0].gtin == "6290360375694"
    assert result.proposals[0].price_eur == Decimal("30.99")


def test_daily_uses_injected_collect():
    calls = []

    def collect(fetch_page, retailer, **kw):
        calls.append(retailer)
        return SimpleNamespace(
            proposals=[_pm_proposal()], rejected=[], pages_fetched=1,
            products_seen=2, complete=True, stop_reason=None,
            cooldown_until=None)

    state = {}
    ledger = run_shopify_daily(
        retailer="perfumemarket", enabled=True, state=state,
        fetch_page=lambda p: (200, {"products": []}),
        currency_evidence=None, robots_checked_at=NOW,
        terms_checked_at=NOW, promote=lambda p: True, now=NOW,
        collect=collect)
    assert calls == ["perfumemarket"]
    assert ledger["proposals"] == 1 and ledger["promoted"] == 1
    assert ledger["shipping"] is None and ledger["total"] is None
    assert state["last_fetch_at"] == NOW


def _row(store_slug, variant, price, url, captured):
    offer = SimpleNamespace(
        product_variant_id=variant, price=Decimal(price), url=url,
        captured_at=captured)
    store = SimpleNamespace(id=store_slug, slug=store_slug)
    return (offer, store, SimpleNamespace())


def test_read_dedupe_one_offer_per_store_variant():
    from app.search.catalog import _dedupe_offers

    rows = [
        # Easycosmetic mirror con/senza ?variant=, stesso prezzo
        _row("easycosmetic-de", "v1", "76.99",
             "https://www.easycosmetic.de/x.aspx?variant=34902", NOW),
        _row("easycosmetic-de", "v1", "76.99",
             "https://www.easycosmetic.de/x.aspx",
             NOW + timedelta(seconds=11)),
        # Sabina locale mirror, prezzi diversi: una sola offerta,
        # vince la cattura piu' fresca
        _row("sabina-es", "v2", "47.45",
             "https://www.sabina.com/es/x.html", NOW),
        _row("sabina-es", "v2", "49.35",
             "https://www.sabina.com/it/x.html",
             NOW + timedelta(hours=1)),
        # store diverso stessa variante: resta
        _row("orioudh", "v1", "31.85",
             "https://orioudh.com/products/x?variant=9", NOW),
    ]
    kept = _dedupe_offers(rows)
    assert len(kept) == 3
    by_store = {store.slug: offer for offer, store, _ in kept}
    assert by_store["sabina-es"].price == Decimal("49.35")
    assert by_store["easycosmetic-de"].captured_at == \
        NOW + timedelta(seconds=11)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(f"{len(fns)}/{len(fns)} verdi")
