import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.connectors.shopify_orioudh_live import (
    CurrencyEvidence, classify_product_type, collect_catalog, filter_payload)
from backend.app.workers.shopify_daily import run_shopify_daily

NOW = datetime(2026, 12, 13, 4, 0, tzinfo=timezone.utc)
EV = CurrencyEvidence("orioudh", "EUR",
                      "https://orioudh.com/products/fig-cream", NOW, True)


def prod(i, ptype="Unisex", title=None, price="38.90"):
    return {"title": title or f"Profumo {i} Eau de Parfum",
            "vendor": "Gulf Orchid", "handle": f"p{i}",
            "product_type": ptype,
            "variants": [{"id": 1000 + i, "title": "100 ml",
                          "price": price, "available": True, "sku": str(i)}]}


def page_of(n, start=0):
    return {"products": [prod(start + i) for i in range(n)]}


def test_type_filter():
    assert classify_product_type("Unisex") == "fragrance"
    assert classify_product_type("Gift Set") == "excluded_type"
    assert classify_product_type("Deodorant") == "excluded_type"
    assert classify_product_type("Perfume Oil") == "excluded_type"
    assert classify_product_type("") == "unknown_product_type"
    assert classify_product_type("Accessories") == "unknown_product_type"
    f, r = filter_payload({"products": [prod(1), prod(2, "Gift Set")]})
    assert len(f["products"]) == 1 and r == [(None, "excluded_type")]


def test_currency_evidence_gates():
    assert EV.validate(NOW) is None
    old = CurrencyEvidence("orioudh", "EUR", EV.source_url,
                           NOW - timedelta(days=31), True)
    assert old.validate(NOW) == "currency_evidence_expired"
    bad = CurrencyEvidence("orioudh", "EUR", "https://evil.example/x",
                           NOW, True)
    assert bad.validate(NOW) == "currency_source_host_not_allowlisted"
    mismatch = CurrencyEvidence("orioudh", "EUR", EV.source_url, NOW, False)
    assert mismatch.validate(NOW) == "currency_sample_price_mismatch"


def test_pagination_complete_short_page():
    pages = {1: (200, page_of(250)), 2: (200, page_of(3, 250))}
    r = collect_catalog(lambda p: pages[p], "orioudh", captured_at=NOW,
                        currency_evidence=EV, sleep=lambda s: None)
    assert r.complete and r.pages_fetched == 2 and r.products_seen == 253
    assert len(r.proposals) == 253


def test_pagination_http_stop_cooldown_incomplete():
    pages = {1: (200, page_of(250)), 2: (429, None)}
    r = collect_catalog(lambda p: pages[p], "orioudh", captured_at=NOW,
                        currency_evidence=EV, sleep=lambda s: None)
    assert not r.complete and r.stop_reason == "http_429"
    assert r.cooldown_until == NOW + timedelta(hours=6)


def test_pagination_truncated_and_dedupe_across_pages():
    dup = page_of(250)  # stessi variant id di pagina 1
    r = collect_catalog(lambda p: (200, dup), "orioudh", captured_at=NOW,
                        currency_evidence=EV, max_pages=2,
                        sleep=lambda s: None)
    assert not r.complete and r.stop_reason == "max_pages_truncated"
    assert len(r.proposals) == 250  # dedupe tra pagine


def test_no_currency_evidence_no_fetch():
    called = []
    r = collect_catalog(lambda p: called.append(p) or (200, page_of(1)),
                        "orioudh", captured_at=NOW, currency_evidence=None)
    assert r.stop_reason == "currency_evidence_missing" and not called


def _daily(state, fetch, **kw):
    kw.setdefault("enabled", True)
    kw.setdefault("currency_evidence", EV)
    kw.setdefault("robots_checked_at", NOW)
    kw.setdefault("terms_checked_at", NOW)
    kw.setdefault("now", NOW)
    return run_shopify_daily(retailer="orioudh", state=state,
                             fetch_page=fetch, **kw)


def test_worker_disabled_and_too_soon():
    fetch = lambda p: (200, page_of(1))
    assert _daily({}, fetch, enabled=False)["skipped"] == "disabled"
    st = {"last_fetch_at": NOW - timedelta(hours=2)}
    assert _daily(st, fetch)["skipped"] == "too_soon_1x_day"
    st = {"cooldown_until": NOW + timedelta(hours=1)}
    assert _daily(st, fetch)["skipped"] == "cooldown"


def test_worker_dry_run_and_promote():
    fetch = lambda p: (200, {"products": [prod(1), prod(2, "Gift Set")]})
    st = {}
    led = _daily(st, fetch)
    assert led["dry_run"] and led["proposals"] == 1 and led["promoted"] == 0
    assert led["complete"] and led["shipping"] is None and led["total"] is None
    assert st["last_fetch_at"] == NOW
    st2 = {}
    led2 = _daily(st2, fetch, promote=lambda p: True)
    assert led2["promoted"] == 1 and not led2["dry_run"]


def test_worker_blocked_sets_cooldown_no_last_fetch():
    st = {}
    led = _daily(st, lambda p: (403, None))
    assert led["skipped"] == "http_403"
    assert st["cooldown_until"] == NOW + timedelta(hours=6)
    assert "last_fetch_at" not in st


def test_worker_expired_robots_terms():
    led = _daily({}, lambda p: (200, page_of(1)),
                 robots_checked_at=NOW - timedelta(days=91))
    assert led["skipped"] == "robots_terms_missing_or_expired"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn(); print("ok", fn.__name__)
    print(f"{len(fns)}/{len(fns)} verdi")
