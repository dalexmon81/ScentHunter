import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.connectors.perfumemarket_shopify import (
    StoreEvidence, collect_catalog, gs1_valid, match_proposals,
    parse_products)

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
EV = StoreEvidence(
    "EUR", "https://perfumemarket.eu/products/x", True, True,
    "https://perfumemarket.eu/products/x", NOW)


def prod(ptype="Perfume", title="French Avenue Liquid Brun 100ml EDP - Men",
         vendor="French Avenue", sku="6290360375694", price="30.99",
         avail=True, vid=1):
    return {"product_type": ptype, "title": title, "vendor": vendor,
            "handle": "liquid-brun",
            "variants": [{"id": vid, "sku": sku, "price": price,
                          "available": avail, "title": "Default Title"}]}


def parse(products, ev=EV):
    return parse_products({"products": products}, captured_at=NOW,
                          evidence=ev, now=NOW)


def test_only_perfume_exact():
    r = parse([prod(), prod(ptype="Skincare", vid=2),
               prod(ptype="perfume", vid=3), prod(ptype="", vid=4)])
    assert len(r.proposals) == 1
    assert r.reason_counts() == {"not_perfume_type": 3}


def test_gtin_from_sku_proven():
    p = parse([prod()]).proposals[0]
    assert p.gtin == "6290360375694" and float(p.price_eur) == 30.99
    assert p.concentration == "Eau de Parfum" and p.size_ml == 100


def test_gtin_invalid_sku_no_gtin_but_proposal():
    p = parse([prod(sku="12345")]).proposals[0]
    assert p.gtin is None and p.sku == "12345"


def test_evidence_gates():
    for ev, reason in [
            (None, "evidence_missing"),
            (StoreEvidence("USD", EV.currency_source_url, True, True,
                           EV.gtin_source_url, NOW), "currency_not_eur"),
            (StoreEvidence("EUR", EV.currency_source_url, True, False,
                           EV.gtin_source_url, NOW), "sku_gtin_not_proven"),
            (StoreEvidence("EUR", EV.currency_source_url, True, True,
                           EV.gtin_source_url,
                           NOW - timedelta(days=31)), "evidence_expired")]:
        r = parse([prod()], ev=ev)
        assert not r.proposals and r.rejected[0][1] == reason, reason


def test_identity_gates():
    assert parse([prod(title="Liquid Brun EDP")]).rejected[0][1] == \
        "size_missing_or_ambiguous"
    assert parse([prod(title="Liquid Brun 100ml")]).rejected[0][1] == \
        "concentration_missing_or_ambiguous"
    assert parse([prod(avail="yes")]).rejected[0][1] == \
        "availability_ambiguous"
    assert parse([prod(price="0")]).rejected[0][1] == "price_not_positive"


def test_gtin_duplicate_rejected():
    r = parse([prod(), prod(vid=2)])
    assert len(r.proposals) == 1
    assert r.reason_counts() == {"gtin_duplicate": 1}


def test_gs1():
    assert gs1_valid("6290360375694")
    assert not gs1_valid("6290360375695")
    assert not gs1_valid("ABC")


def test_match_gtin_first_then_identity():
    props = parse([prod(), prod(vid=2, sku="4006381333931",
                                 title="Other 50ml EDT", vendor="Brand")]).proposals
    matched, unmatched = match_proposals(
        props, {"6290360375694": "v-liquid"}, {})
    assert matched[0][1:] == ("v-liquid", "gtin")
    assert unmatched[0][1] == "gtin_not_in_catalog"


def test_collect_pagination_and_cooldown():
    pages = {1: (200, {"products": [prod()]}),
             2: (429, None)}
    r = collect_catalog(lambda p: pages[p], captured_at=NOW, evidence=EV,
                        sleep=lambda s: None, now=NOW)
    # pagina corta = completa, niente seconda richiesta
    assert r.complete and r.pages_fetched == 1 and len(r.proposals) == 1
    full = {"products": [prod(vid=i, sku=None) for i in range(250)]}
    r2 = collect_catalog(lambda p: (200, full) if p == 1 else (429, None),
                         captured_at=NOW, evidence=EV,
                         sleep=lambda s: None, now=NOW)
    assert not r2.complete and r2.stop_reason == "http_429"
    assert r2.cooldown_until == NOW + timedelta(hours=6)
