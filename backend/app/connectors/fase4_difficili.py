"""Fase 4 retailer difficili: preparazione (NON attivi).

Planning reale Fase 0-11, Fase 4: Notino via API.SH (termini scritti),
Bplatz solo arabi con prova live, Deloox via feed/accordo (mai bypass
anti-bot). Uscita: 9/9 retailer attivi. Questo staging prepara solo i
gate: logica pura, nessuna rete, nessuna attivazione, nessuna promozione.

Regole specifiche:
- Notino: unica via API.SH dopo conferma termini per iscritto;
  freschezza provider_fetched_at <12h (un record API.SH non porta mai
  source_updated_at: se presente e' evidenza incoerente); scraping e
  altre vie rifiutati.
- Bplatz: vende solo profumi arabi (non Dior): brand fuori allowlist
  araba = rifiuto, mai falso match designer; riattivazione solo dopo
  prova live del fallback first-party con campione arabo.
- Deloox: protezione anti-bot, mai bypass: unica via feed affiliato,
  accordo diretto o API autorizzata; scraping sempre rifiutato.
Comuni: EUR esplicito, captured_at <24h, GTIN solo esplicito GS1-valido
(mai SKU/titolo/URL; la fixture Liquid Brun non valida va scartata),
spedizione non verificata dichiarata (totale null, mai inventato),
403/429 stop + cooldown 6h, rate >=2s, ordinamento mai influenzato.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

GTIN_EXPLICIT_SOURCES = frozenset({"jsonld", "product_page_label", "feed", "api"})
REQUIRED = {"brand": "french avenue", "fragrance": "liquid brun",
            "concentration": "eau de parfum", "size_ml": 100}
DESTINATIONS = ("LU", "BE", "FR", "DE", "IT", "NL")
# Brand arabi/nicchia ammessi per Bplatz (allowlist, non esaustiva del
# catalogo: un brand nuovo va aggiunto con prova, mai presunto).
ARABIC_BRANDS = frozenset({
    "french avenue", "rasasi", "lattafa", "armaf", "afnan",
    "swiss arabian", "al haramain", "ajmal", "al rehab", "ard al zaafaran",
    "fragrance world", "maison alhambra", "paris corner", "khadlaj",
    "ibrahim al qurashi", "ahmed al maghribi", "gissah", "reef",
})

@dataclass(frozen=True)
class RetailerSpec:
    store_slug: str
    name: str
    hosts: frozenset
    allowed_routes: frozenset
    notes: str = ""

SPECS = {
    "notino-de": RetailerSpec("notino-de", "Notino",
        frozenset({"notino.de", "www.notino.de", "notino.fr", "www.notino.fr",
                   "notino.it", "www.notino.it", "notino.nl", "www.notino.nl",
                   "notino.be", "www.notino.be"}),
        frozenset({"api_sh"}),
        "Solo API.SH dopo termini scritti; provider_fetched_at <12h."),
    "bplatz": RetailerSpec("bplatz", "Bplatz",
        frozenset({"bplatz.com", "www.bplatz.com", "bplatz.de", "www.bplatz.de"}),
        frozenset({"feed", "api", "respectful_scraping_documented"}),
        "Solo profumi arabi, non Dior; prova live fallback prima di riattivare."),
    "deloox-de": RetailerSpec("deloox-de", "Deloox",
        frozenset({"deloox.de", "www.deloox.de", "deloox.be", "www.deloox.be",
                   "deloox.nl", "www.deloox.nl"}),
        frozenset({"feed", "direct_agreement", "api"}),
        "Anti-bot: mai bypass; solo feed/accordo/API autorizzata."),
}

@dataclass(frozen=True)
class ProofPlan:
    queries: tuple = ("French Avenue Liquid Brun", "Rasasi Hawas Kobra",
                      "Azzaro The Most Wanted")
    max_queries: int = 3
    max_product_pages: int = 6
    delay_seconds: float = 2.0
    blocked_cooldown_hours: float = 6.0
    min_offers: int = 3
    def clamped(self) -> "ProofPlan":
        return ProofPlan(
            queries=tuple(self.queries)[:5],
            max_queries=max(1, min(int(self.max_queries), 5)),
            max_product_pages=max(1, min(int(self.max_product_pages), 10)),
            delay_seconds=max(2.0, float(self.delay_seconds)),
            blocked_cooldown_hours=max(6.0, float(self.blocked_cooldown_hours)),
            min_offers=max(1, min(int(self.min_offers), 10)))

def gs1_valid(gtin: str) -> bool:
    d = str(gtin or "").strip()
    if len(d) not in (8, 12, 13, 14) or not d.isdigit():
        return False
    total = sum(int(ch) * (3 if i % 2 == 0 else 1)
                for i, ch in enumerate(reversed(d[:-1])))
    return (10 - total % 10) % 10 == int(d[-1])

def _parse_ts(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

def _fresh(ts, now, hours, label, r):
    if ts is None:
        r.append(f"{label}_invalid")
    elif ts > now + timedelta(minutes=5):
        r.append(f"{label}_future")
    elif now - ts >= timedelta(hours=hours):
        r.append(f"{label}_stale_{hours}h")

def validate_offer(store_slug: str, offer: dict, *, now: datetime) -> list[str]:
    spec = SPECS.get(store_slug)
    if spec is None:
        return ["unknown_retailer"]
    r: list[str] = []
    url = str(offer.get("product_url") or "")
    p = urlparse(url)
    if p.scheme != "https":
        r.append("not_https")
    if p.hostname not in spec.hosts:
        r.append("host_not_allowlisted")
    route = offer.get("route")
    if route not in spec.allowed_routes:
        r.append("route_not_authorized_for_retailer")
    try:
        price = Decimal(str(offer.get("price")))
        if not price.is_finite() or price <= 0:
            r.append("price_not_positive")
    except (InvalidOperation, TypeError, ValueError):
        r.append("price_invalid")
    if offer.get("currency") != "EUR" or offer.get("currency_explicit") is not True:
        r.append("eur_not_explicit")
    signals = offer.get("availability_signals") or [offer.get("availability")]
    vals = {s for s in signals if s in ("in_stock", "out_of_stock")}
    if len(vals) != 1:
        r.append("availability_ambiguous")
    for key in ("brand", "fragrance", "concentration"):
        if not str(offer.get(key) or "").strip():
            r.append(f"{key}_missing")
    size = offer.get("size_ml")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        r.append("size_ml_invalid")
    gtin = offer.get("gtin")
    if gtin:
        if not gs1_valid(str(gtin)):
            r.append("gtin_not_gs1_valid")
        if offer.get("gtin_source") not in GTIN_EXPLICIT_SOURCES:
            r.append("gtin_source_not_explicit")
    _fresh(_parse_ts(offer.get("captured_at")), now, 24, "captured_at", r)
    if store_slug == "notino-de":
        # API.SH: freschezza provider <12h; source_updated_at mai presente.
        _fresh(_parse_ts(offer.get("provider_fetched_at")), now, 12,
               "provider_fetched_at", r)
        if offer.get("source_updated_at"):
            r.append("api_sh_source_updated_at_unexpected")
    if store_slug == "bplatz":
        brand = str(offer.get("brand") or "").strip().lower()
        if brand and brand not in ARABIC_BRANDS:
            r.append("bplatz_non_arabic_brand")
    return r

def _is_required(offer: dict) -> bool:
    return (str(offer.get("brand") or "").strip().lower() == REQUIRED["brand"]
            and str(offer.get("fragrance") or "").strip().lower() == REQUIRED["fragrance"]
            and str(offer.get("concentration") or "").strip().lower() == REQUIRED["concentration"]
            and offer.get("size_ml") == REQUIRED["size_ml"])

@dataclass
class ProofResult:
    store_slug: str
    passed: bool
    valid_offers: int
    required_present: bool
    rejections: dict = field(default_factory=dict)
    blockers: list = field(default_factory=list)

def evaluate_proof(store_slug: str, offers: list[dict], *, now: datetime,
                   plan: ProofPlan = ProofPlan()) -> ProofResult:
    plan = plan.clamped()
    if store_slug not in SPECS:
        return ProofResult(store_slug, False, 0, False, {}, ["unknown_retailer"])
    seen, valid, rejections = set(), [], {}
    for offer in offers or []:
        url = str(offer.get("product_url") or "")
        reasons = validate_offer(store_slug, offer, now=now)
        if url in seen:
            reasons.append("duplicate_url")
        seen.add(url)
        if reasons:
            rejections[url or "<no-url>"] = reasons
        else:
            valid.append(offer)
    required = any(_is_required(o) for o in valid)
    blockers = []
    if len(valid) < plan.min_offers:
        blockers.append("too_few_valid_offers")
    if not required:
        blockers.append("liquid_brun_missing")
    return ProofResult(store_slug, not blockers, len(valid), required,
                       rejections, blockers)

@dataclass
class ActivationEvidence:
    authorized_route: str | None = None
    robots_terms_checked_on: str | None = None
    shipping_census_complete: bool = False
    shipping_unverified_declared: bool = False
    rate_limit_seconds: float = 2.0
    blocked_cooldown_hours: float = 6.0
    # Notino
    api_sh_terms_confirmed_written_on: str | None = None
    # Bplatz
    arabic_sample_verified: bool = False
    # Deloox
    agreement_reference: str | None = None
    anti_bot_bypass_used: bool = False

def activation_blockers(store_slug: str, ev: ActivationEvidence,
                        proof: ProofResult) -> list[str]:
    spec = SPECS.get(store_slug)
    if spec is None:
        return ["unknown_retailer"]
    b = []
    if ev.authorized_route not in spec.allowed_routes:
        b.append("authorized_route_missing_or_forbidden")
    if ev.anti_bot_bypass_used:
        b.append("anti_bot_bypass_forbidden")
    if store_slug == "notino-de" and not ev.api_sh_terms_confirmed_written_on:
        b.append("api_sh_terms_not_confirmed_written")
    if store_slug == "bplatz" and not ev.arabic_sample_verified:
        b.append("bplatz_arabic_sample_not_verified")
    if store_slug == "deloox-de" and ev.authorized_route in (
            "feed", "direct_agreement", "api") and not ev.agreement_reference:
        b.append("deloox_agreement_reference_missing")
    if not ev.robots_terms_checked_on:
        b.append("robots_terms_not_checked")
    if not proof.passed or proof.store_slug != store_slug:
        b.append("live_proof_not_passed")
    if not (ev.shipping_census_complete or ev.shipping_unverified_declared):
        b.append("shipping_census_missing")
    if ev.rate_limit_seconds < 2.0:
        b.append("rate_limit_too_fast")
    if ev.blocked_cooldown_hours < 6.0:
        b.append("cooldown_too_short")
    return b

def stop_decision(http_status: int | None) -> str:
    if http_status in (403, 429):
        return "stop_blocked_cooldown_6h"
    if http_status is not None and http_status >= 500:
        return "stop_retailer_error"
    return "continue"
