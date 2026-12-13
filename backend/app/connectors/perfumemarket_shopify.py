"""Perfumemarket Shopify: solo product_type=Perfume, GTIN-first.

Evidenza 2026-12-13 (1 richiesta pagina 1): 250 prodotti, solo 20
tipo Perfume (resto skincare/haircare/body) -> filtro esatto
obbligatorio, mai allow generico. Liquid Brun 30,99 EUR disponibile
gia' in pagina 1. SKU = GTIN provato sul campione: pagina prodotto
dichiara UPC 6290360375694 == sku JSON, prezzo/disponibilita'
coerenti; 250/250 SKU pagina 1 GS1-validi. GTIN da SKU solo con
evidenza store datata (campione UPC==SKU), mai presunto.
products.json non dichiara valuta: EUR solo da evidenza datata.
Propose-only, gate identita' invariati, mai bypass (403/429/5xx
stop + cooldown 6h nel worker). Spedizione non censita (solo FR
gratis >100 EUR dichiarata) = totale null, mai inventato.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

HOST = "perfumemarket.eu"
PAGE_LIMIT = 250
MAX_PAGES_HARD = 20
EVIDENCE_MAX_AGE = timedelta(days=30)
ROBOTS_TERMS_MAX_AGE = timedelta(days=90)

_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*ml\b", re.I)
_CONC = [
    (re.compile(r"extrait|extract\s+de\s+parfum", re.I), "Extrait de Parfum"),
    (re.compile(r"\bedp\b|eau\s+de\s+parfum", re.I), "Eau de Parfum"),
    (re.compile(r"\bedt\b|eau\s+de\s+toilette", re.I), "Eau de Toilette"),
    (re.compile(r"eau\s+de\s+cologne|\bedc\b", re.I), "Eau de Cologne"),
    (re.compile(r"\bparfum\b", re.I), "Parfum"),
]


def gs1_valid(value) -> bool:
    """GTIN-8/12/13/14 con check digit GS1."""
    s = str(value or "").strip()
    if not s.isdigit() or len(s) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in s]
    check = digits.pop()
    total = sum(d * (3 if i % 2 == 0 else 1)
                for i, d in enumerate(reversed(digits)))
    return (10 - total % 10) % 10 == check


@dataclass
class StoreEvidence:
    """Prove store datate fuori da products.json, con scadenza."""
    currency: str
    currency_source_url: str      # pagina con JSON-LD priceCurrency
    sample_price_match: bool      # prezzo JSON == pagina campione
    sku_is_gtin_sample: bool      # UPC pagina == sku JSON campione
    gtin_source_url: str
    checked_at: datetime

    def validate(self, now=None) -> str | None:
        now = now or datetime.now(timezone.utc)
        if self.currency != "EUR":
            return "currency_not_eur"
        for url in (self.currency_source_url, self.gtin_source_url):
            if urlparse(url).hostname != HOST:
                return "evidence_host_not_allowlisted"
        if not self.sample_price_match:
            return "currency_sample_price_mismatch"
        if not self.sku_is_gtin_sample:
            return "sku_gtin_not_proven"
        if self.checked_at > now:
            return "evidence_future"
        if now - self.checked_at > EVIDENCE_MAX_AGE:
            return "evidence_expired"
        return None


def dated_check_valid(checked_at, now=None,
                      max_age=ROBOTS_TERMS_MAX_AGE) -> bool:
    now = now or datetime.now(timezone.utc)
    return bool(checked_at) and checked_at <= now and \
        now - checked_at <= max_age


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
    gtin: str | None = None       # solo SKU GS1-valido + evidenza store
    sku: str | None = None


@dataclass
class ParseResult:
    proposals: list = field(default_factory=list)
    rejected: list = field(default_factory=list)  # (variant_id|None, reason)

    def reason_counts(self) -> dict:
        return dict(Counter(r for _, r in self.rejected))


def parse_products(payload, *, captured_at, evidence: StoreEvidence,
                   now=None):
    """Solo Perfume esatto; GTIN-first ma identita' sempre richiesta."""
    out = ParseResult()
    err = evidence.validate(now or captured_at) if evidence else \
        "evidence_missing"
    if err:
        out.rejected.append((None, err)); return out
    seen_variants, seen_gtins = set(), set()
    for prod in (payload or {}).get("products") or []:
        if (prod.get("product_type") or "").strip() != "Perfume":
            out.rejected.append((None, "not_perfume_type")); continue
        title = (prod.get("title") or "").strip()
        vendor = (prod.get("vendor") or "").strip()
        handle = (prod.get("handle") or "").strip()
        if not title or not vendor or not handle:
            out.rejected.append((None, "incomplete_identity")); continue
        for var in prod.get("variants") or []:
            vid = var.get("id")
            if not isinstance(vid, int) or vid in seen_variants:
                out.rejected.append((vid, "variant_id_invalid_or_dup"))
                continue
            seen_variants.add(vid)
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
                out.rejected.append((vid, "size_missing_or_ambiguous"))
                continue
            concs = {c for rx, c in _CONC if rx.search(text)}
            if len(concs) > 1:
                concs.discard("Parfum")
            if len(concs) != 1:
                out.rejected.append(
                    (vid, "concentration_missing_or_ambiguous")); continue
            sku = (str(var.get("sku")).strip() if var.get("sku") else None)
            gtin = sku if sku and gs1_valid(sku) else None
            if gtin and gtin in seen_gtins:
                out.rejected.append((vid, "gtin_duplicate")); continue
            if gtin:
                seen_gtins.add(gtin)
            url = f"https://{HOST}/products/{handle}?variant={vid}"
            out.proposals.append(Proposal(
                "perfumemarket", vid, title, vendor, price,
                var["available"], sizes.pop(), concs.pop(), url,
                captured_at, gtin=gtin, sku=sku))
    return out


def match_proposals(proposals, gtin_index, identity_index):
    """GTIN-first: match esatto per GTIN; fallback identita' esplicita
    (brand, fragranza, concentrazione, formato) solo senza GTIN o
    GTIN fuori catalogo. Mai match per titolo sporco. Ritorna
    (matched [(proposal, variant_id, via)], unmatched [(proposal, reason)]).
    """
    matched, unmatched = [], []
    for p in proposals:
        if p.gtin and p.gtin in gtin_index:
            matched.append((p, gtin_index[p.gtin], "gtin")); continue
        key = (p.vendor.strip().lower(), p.title.strip().lower(),
               p.concentration, p.size_ml)
        if key in identity_index:
            matched.append((p, identity_index[key], "identity")); continue
        unmatched.append((p, "gtin_not_in_catalog" if p.gtin
                          else "identity_not_in_catalog"))
    return matched, unmatched


@dataclass
class CollectionResult:
    proposals: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    pages_fetched: int = 0
    products_seen: int = 0
    complete: bool = False
    stop_reason: str | None = None
    cooldown_until: datetime | None = None

    def reason_counts(self) -> dict:
        return dict(Counter(r for _, r in self.rejected))


def collect_catalog(fetch_page, *, captured_at, evidence,
                    max_pages=MAX_PAGES_HARD, delay_s=2.0,
                    sleep=time.sleep, now=None):
    """Paginazione sequenziale 1 GET/pagina (worker: UA identificabile,
    delay >=2s, 1x/giorno). Pagina corta/vuota = completa; HTTP
    errore = stop incompleto + cooldown 6h, mai bypass/retry.
    Incompleta => mai inferire cancellazioni dai mancanti."""
    now = now or captured_at
    out = CollectionResult()
    err = evidence.validate(now) if evidence else "evidence_missing"
    if err:
        out.stop_reason = err; return out
    max_pages = max(1, min(int(max_pages), MAX_PAGES_HARD))
    delay_s = max(2.0, float(delay_s))
    for page in range(1, max_pages + 1):
        if page > 1:
            sleep(delay_s)
        status, payload = fetch_page(page)
        out.pages_fetched += 1
        if status != 200 or not isinstance(payload, dict):
            out.stop_reason = f"http_{status}"
            out.cooldown_until = now + timedelta(hours=6)
            return out
        products = payload.get("products") or []
        out.products_seen += len(products)
        parsed = parse_products(payload, captured_at=captured_at,
                                evidence=evidence, now=now)
        out.proposals.extend(parsed.proposals)
        out.rejected.extend(parsed.rejected)
        if len(products) < PAGE_LIMIT:
            out.complete = True
            return out
    out.stop_reason = "max_pages_truncated"
    return out
