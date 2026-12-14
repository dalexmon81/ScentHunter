import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.connectors.shopify_products import (
    robots_allows, plan_fetch, on_http_status, parse_products)

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
ROBOTS = "User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /cart/\n"

def payload(**var):
    v = {"id": 123, "title": "100 ml", "price": "30.99",
         "available": True, "sku": "ABC"}
    v.update(var)
    return {"products": [{"title": "Liquid Brun Eau de Parfum",
            "vendor": "French Avenue", "handle": "liquid-brun",
            "variants": [v]}]}

def parse(p, retailer="perfumemarket", **kw):
    kw.setdefault("currency", "EUR"); kw.setdefault("currency_explicit", True)
    return parse_products(p, retailer, captured_at=NOW, **kw)

def test_robots_allows_products_json():
    assert robots_allows(ROBOTS, "/products.json")
    assert not robots_allows(ROBOTS, "/admin")
    assert not robots_allows("User-agent: *\nDisallow: /products.json\n")

def test_plan_disabled_and_gates():
    p = plan_fetch("orioudh", enabled=False, robots_checked_at=NOW,
                   terms_checked_at=NOW, now=NOW)
    assert p.blocked_reason == "disabled" and not p.urls
    p = plan_fetch("orioudh", enabled=True, robots_checked_at=None,
                   terms_checked_at=NOW, now=NOW)
    assert p.blocked_reason == "robots_terms_not_checked"

def test_plan_1x_day_and_clamps():
    p = plan_fetch("orioudh", enabled=True, robots_checked_at=NOW,
                   terms_checked_at=NOW, now=NOW, max_pages=999, delay_s=0)
    assert len(p.urls) == 20 and p.delay_s == 2.0
    assert "limit=250&page=1" in p.urls[0]
    p = plan_fetch("orioudh", enabled=True, robots_checked_at=NOW,
                   terms_checked_at=NOW, now=NOW,
                   last_fetch_at=NOW - timedelta(hours=2))
    assert p.blocked_reason == "too_soon_1x_day"

def test_blocked_status_cooldown():
    r = on_http_status(429, NOW)
    assert r["stop"] and r["cooldown_until"] == NOW + timedelta(hours=6)
    assert not on_http_status(200, NOW)["stop"]

def test_parse_ok_no_gtin_from_sku():
    r = parse(payload())
    assert len(r.proposals) == 1
    p = r.proposals[0]
    assert p.size_ml == 100 and p.concentration == "EDP" and p.gtin is None
    assert p.url.endswith("?variant=123")

def test_currency_must_be_explicit():
    assert parse(payload(), currency_explicit=False).rejected
    assert parse(payload(), currency="RON").rejected

def test_identity_gates():
    assert parse(payload(available="yes")).rejected[0][1] == "availability_ambiguous"
    assert parse(payload(price="0")).rejected
    p = payload(); p["products"][0]["title"] = "Liquid Brun"
    assert "concentration" in parse(p).rejected[0][1]
    p = payload(title="Default Title")
    assert "size" in parse(p).rejected[0][1]

def test_bplatz_arabic_only():
    r = parse(payload(), retailer="bplatz", arabic_vendors=["Lattafa"])
    assert r.rejected[0][1] == "bplatz_non_arabic_vendor"
    r = parse(payload(), retailer="bplatz", arabic_vendors=["French Avenue"])
    assert len(r.proposals) == 1

def test_dedupe_variant():
    p = payload(); p["products"][0]["variants"].append(dict(p["products"][0]["variants"][0]))
    r = parse(p)
    assert len(r.proposals) == 1 and r.rejected

if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn(); print("ok", fn.__name__)
    print(f"{len(fns)}/{len(fns)} verdi")
