"""Piano B: connettore Shopify products.json (1x/giorno), propose-only.

Evidenza 2026-12-13: robots.txt dei 4 retailer (template Shopify) ha
`User-agent: * / Allow: /` e nessun Disallow su /products.json; i termini
pubblicati (Orioudh, Parfumcity, Bplatz, Perfumemarket) non contengono
divieti di accesso automatizzato. Non e' un feed concesso: enabled=False
di default, attivazione per-retailer solo con robots/termini ricontrollati
e datati. Mai bypass: 403/429 = stop + cooldown 6h.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

RETAILERS = {
    "orioudh": {"host": "orioudh.com", "arabic_only": False},
    "parfumcity-nl": {"host": "www.parfumcity.nl", "arabic_only": False},
    "bplatz": {"host": "bplatz.de", "arabic_only": True},
    "perfumemarket": {"host": "perfumemarket.eu", "arabic_only": False},
}
MAX_PAGES_HARD = 20
PAGE_LIMIT = 250
MIN_INTERVAL = timedelta(hours=20)  # ~1x/giorno, mai a raffica
MIN_DELAY_S = 2.0
COOLDOWN = timedelta(hours=6)

_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*ml\b", re.I)
_CONC = [
    (re.compile(r"eau de parfum|\bedp\b", re.I), "EDP"),
    (re.compile(r"eau de toilette|\bedt\b", re.I), "EDT"),
    (re.compile(r"extrait de parfum", re.I), "Extrait"),
    (re.compile(r"\bparfum\b", re.I), "Parfum"),
]


def robots_allows(robots_text: str, path: str = "/products.json") -> bool:
    """RFC9309 semplificato per gruppo '*': longest match vince."""
    rules, in_star = [], False
    for raw in robots_text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = (p.strip() for p in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            in_star = val == "*"
        elif in_star and key in ("allow", "disallow") and val:
            rules.append((key, val))
    best = None
    for kind, pat in rules:
        regex = "^" + re.escape(pat).replace(r"\*", ".*").replace(r"\$", "$")
        if re.match(regex, path):
            if best is None or len(pat) > len(best[1]) or (
                len(pat) == len(best[1]) and kind == "allow"
            ):
                best = (kind, pat)
    return best is None or best[0] == "allow"


@dataclass
class FetchPlan:
    retailer: str
    urls: list
    delay_s: float
    blocked_reason: str | None = None


def plan_fetch(retailer, *, enabled, robots_checked_at, terms_checked_at,
               last_fetch_at=None, cooldown_until=None, now=None,
               max_pages=10, delay_s=2.0):
    now = now or datetime.now(timezone.utc)
    if retailer not in RETAILERS:
        return FetchPlan(retailer, [], delay_s, "unknown_retailer")
    if not enabled:
        return FetchPlan(retailer, [], delay_s, "disabled")
    if not robots_checked_at or not terms_checked_at:
        return FetchPlan(retailer, [], delay_s, "robots_terms_not_checked")
    if cooldown_until and now < cooldown_until:
        return FetchPlan(retailer, [], delay_s, "cooldown")
    if last_fetch_at and now - last_fetch_at < MIN_INTERVAL:
        return FetchPlan(retailer, [], delay_s, "too_soon_1x_day")
    pages = max(1, min(int(max_pages), MAX_PAGES_HARD))
    host = RETAILERS[retailer]["host"]
    urls = [f"https://{host}/products.json?limit={PAGE_LIMIT}&page={p}"
            for p in range(1, pages + 1)]
    return FetchPlan(retailer, urls, max(float(delay_s), MIN_DELAY_S))


def on_http_status(status, now=None):
    """403/429/5xx: stop, cooldown 6h, mai bypass ne' retry a raffica."""
    now = now or datetime.now(timezone.utc)
    if status in (403, 429) or status >= 500:
        return {"stop": True, "cooldown_until": now + COOLDOWN}
    return {"stop": False, "cooldown_until": None}


@dataclass
class Proposal:
    retailer: str
    variant_id: int
    title: str
    vendor: str
    price_eur: Decimal
    available: bool
    size_ml: float
    concentration: str
    url: str
    captured_at: datetime
    sku: str | None = None
    gtin: None = None  # products.json non porta GTIN: mai da SKU/titolo


@dataclass
class ParseResult:
    proposals: list = field(default_factory=list)
    rejected: list = field(default_factory=list)  # (variant_id|None, reason)


def parse_products(payload, retailer, *, captured_at, currency,
                   currency_explicit, arabic_vendors=None):
    """Gate identita': brand/titolo/concentrazione/formato espliciti,
    prezzo EUR esplicito >0, disponibilita' bool, variant id numerico."""
    out = ParseResult()
    if retailer not in RETAILERS:
        out.rejected.append((None, "unknown_retailer")); return out
    if currency != "EUR" or not currency_explicit:
        out.rejected.append((None, "currency_not_explicit_eur")); return out
    host = RETAILERS[retailer]["host"]
    seen = set()
    for prod in (payload or {}).get("products") or []:
        title = (prod.get("title") or "").strip()
        vendor = (prod.get("vendor") or "").strip()
        handle = (prod.get("handle") or "").strip()
        if not title or not vendor or not handle:
            out.rejected.append((None, "incomplete_identity")); continue
        if RETAILERS[retailer]["arabic_only"]:
            allowed = {v.lower() for v in (arabic_vendors or [])}
            if vendor.lower() not in allowed:
                out.rejected.append((None, "bplatz_non_arabic_vendor")); continue
        for var in prod.get("variants") or []:
            vid = var.get("id")
            if not isinstance(vid, int) or vid in seen:
                out.rejected.append((vid, "variant_id_invalid_or_dup")); continue
            seen.add(vid)
            if not isinstance(var.get("available"), bool):
                out.rejected.append((vid, "availability_ambiguous")); continue
            try:
                price = Decimal(str(var.get("price")))
            except (InvalidOperation, TypeError):
                out.rejected.append((vid, "price_invalid")); continue
            if price <= 0:
                out.rejected.append((vid, "price_not_positive")); continue
            text = f"{title} {var.get('title') or ''}"
            sizes = {float(s.replace(",", ".")) for s in _SIZE.findall(text)}
            if len(sizes) != 1:
                out.rejected.append((vid, "size_missing_or_ambiguous")); continue
            concs = {c for rx, c in _CONC if rx.search(text)}
            # EDP/EDT/Extrait specifici vincono sul generico Parfum
            concs.discard("Parfum") if len(concs) > 1 else None
            if len(concs) != 1:
                out.rejected.append((vid, "concentration_missing_or_ambiguous")); continue
            url = f"https://{host}/products/{handle}?variant={vid}"
            if urlparse(url).hostname != host:
                out.rejected.append((vid, "host_not_allowlisted")); continue
            out.proposals.append(Proposal(
                retailer, vid, title, vendor, price, var["available"],
                sizes.pop(), concs.pop(), url, captured_at,
                sku=(var.get("sku") or None)))
    return out
