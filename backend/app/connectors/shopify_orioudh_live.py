"""Attivazione Shopify Orioudh: paginazione completa, valuta-store datata,
filtro tipi. Propose-only sopra shopify_products (PR #1194).

Evidenza campione 2026-12-13: GET orioudh.com/products.json?limit=250&page=1
HTTP 200, 250 prodotti/250 varianti, 136 disponibili; Fig Cream by Gulf
Orchid EDP 100 ml JSON 38.90 available=true = pagina prodotto 38,90 EUR
JSON-LD InStock, stesso variant/SKU. products.json NON dichiara valuta:
currency_explicit solo da evidenza valuta-store datata e non scaduta.
Liquid Brun non era in pagina 1: serve paginazione completa.
Mai bypass: 403/429/5xx = stop + cooldown 6h (on_http_status).
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

try:  # produzione Fly: cwd/PYTHONPATH=/app/backend, root import = app.*
    from app.connectors.shopify_products import (
        MAX_PAGES_HARD, PAGE_LIMIT, RETAILERS, on_http_status,
        parse_products)
except ImportError:  # test/staging da root repo: backend.app.*
    from backend.app.connectors.shopify_products import (
        MAX_PAGES_HARD, PAGE_LIMIT, RETAILERS, on_http_status,
        parse_products)

CURRENCY_EVIDENCE_MAX_AGE = timedelta(days=30)
ROBOTS_TERMS_MAX_AGE = timedelta(days=90)

# Filtro tipi: deny vince sempre; sconosciuto = rifiuto, mai presunto.
_DENY = re.compile(
    r"gift\s*set|coffret|deodorant|body|olio|\boils?\b|attar|candle|soap|"
    r"hair|lotion|shower|after\s*shave|discovery\s*set|sample|miniature",
    re.I)
# 13 Dec dry-run (1172 proposals): product_type "Perfume Oils" leaked
# because deny matched only singular \boil\b while allow matched
# "perfume". Deny now covers oils/attar and wins over allow. Title is
# checked too for oil phrases, so type=Unisex + "Perfume Oil" title
# cannot slip through either.
_DENY_TITLE = re.compile(
    r"\bperfume\s+oils?\b|\bfragrance\s+oils?\b|\bessential\s+oils?\b|"
    r"\battar\b|\bolio\s+profumato\b", re.I)
_ALLOW = re.compile(
    r"unisex|\bmen\b|\bwomen\b|uomo|donna|perfume|parfum|fragrance|"
    r"eau de|extrait|profum", re.I)


def classify_product_type(product_type, title=None) -> str:
    """-> 'fragrance' | 'excluded_type' | 'unknown_product_type'."""
    t = (product_type or "").strip()
    if title and _DENY_TITLE.search(title):
        return "excluded_type"
    if not t:
        return "unknown_product_type"
    if _DENY.search(t):
        return "excluded_type"
    if _ALLOW.search(t):
        return "fragrance"
    return "unknown_product_type"


def filter_payload(payload):
    """Tiene solo tipi fragranza; ritorna (payload_filtrato, rejected)."""
    kept, rejected = [], []
    for prod in (payload or {}).get("products") or []:
        cls = classify_product_type(prod.get("product_type"), prod.get("title"))
        if cls == "fragrance":
            kept.append(prod)
        else:
            rejected.append((None, cls))
    return {"products": kept}, rejected


@dataclass
class CurrencyEvidence:
    """Valuta-store provata fuori da products.json, con scadenza."""
    retailer: str
    currency: str
    source_url: str          # pagina prodotto con JSON-LD priceCurrency
    checked_at: datetime
    sample_price_match: bool  # prezzo JSON == prezzo pagina campione

    def validate(self, now=None) -> str | None:
        now = now or datetime.now(timezone.utc)
        host = RETAILERS.get(self.retailer, {}).get("host")
        if not host:
            return "unknown_retailer"
        if self.currency != "EUR":
            return "currency_not_eur"
        if urlparse(self.source_url).hostname != host:
            return "currency_source_host_not_allowlisted"
        if not self.sample_price_match:
            return "currency_sample_price_mismatch"
        if self.checked_at > now:
            return "currency_evidence_future"
        if now - self.checked_at > CURRENCY_EVIDENCE_MAX_AGE:
            return "currency_evidence_expired"
        return None


def dated_check_valid(checked_at, now=None,
                      max_age=ROBOTS_TERMS_MAX_AGE) -> bool:
    now = now or datetime.now(timezone.utc)
    return bool(checked_at) and checked_at <= now and \
        now - checked_at <= max_age


@dataclass
class CollectionResult:
    proposals: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    pages_fetched: int = 0
    products_seen: int = 0
    complete: bool = False       # terminata da pagina corta/vuota
    stop_reason: str | None = None
    cooldown_until: datetime | None = None
    # complete=False => mai inferire cancellazioni/esauriti dai mancanti

    def reason_counts(self) -> dict:
        return dict(Counter(r for _, r in self.rejected))


def collect_catalog(fetch_page, retailer, *, captured_at, currency_evidence,
                    max_pages=MAX_PAGES_HARD, delay_s=2.0, sleep=time.sleep,
                    now=None):
    """Paginazione sequenziale completa.

    fetch_page(page:int) -> (http_status:int, payload:dict|None), iniettata:
    il worker reale fa 1 GET/pagina con UA identificabile, delay >=2s.
    Stop: pagina < PAGE_LIMIT prodotti (completa) o vuota; errore HTTP =
    stop incompleto + cooldown; tetto pagine pieno = incompleto troncato.
    Dedupe variant id tra pagine. Propose-only: nessuna promozione qui.
    """
    now = now or captured_at
    out = CollectionResult()
    err = currency_evidence.validate(now) if currency_evidence else \
        "currency_evidence_missing"
    if err:
        out.stop_reason = err
        return out
    pages_cap = max(1, min(int(max_pages), MAX_PAGES_HARD))
    seen_variants = set()
    for page in range(1, pages_cap + 1):
        if page > 1:
            sleep(max(float(delay_s), 2.0))
        status, payload = fetch_page(page)
        verdict = on_http_status(status, now)
        if verdict["stop"] or status != 200 or payload is None:
            out.stop_reason = f"http_{status}"
            out.cooldown_until = verdict["cooldown_until"]
            return out
        products = payload.get("products") or []
        out.pages_fetched += 1
        out.products_seen += len(products)
        filtered, type_rejected = filter_payload(payload)
        out.rejected.extend(type_rejected)
        parsed = parse_products(
            filtered, retailer, captured_at=captured_at,
            currency=currency_evidence.currency, currency_explicit=True)
        out.rejected.extend(parsed.rejected)
        for prop in parsed.proposals:
            if prop.variant_id in seen_variants:
                out.rejected.append((prop.variant_id, "variant_dup_across_pages"))
                continue
            seen_variants.add(prop.variant_id)
            out.proposals.append(prop)
        if len(products) < PAGE_LIMIT:
            out.complete = True
            return out
    out.stop_reason = "max_pages_truncated"
    return out
