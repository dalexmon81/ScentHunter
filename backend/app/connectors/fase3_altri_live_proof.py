"""Fase 3 Parfumcity/Orioudh: preparazione prova live (NON attivi).

Logica pura di validazione evidenza, nessuna rete, nessuna attivazione,
nessuna promozione. La prova vera va eseguita dal percorso legacy esistente
solo dopo via autorizzata + robots/termini datati; qui si valuta l'esito.

Specifiche note (fase3-4): entrambi Shopify, variant id obbligatorio
nell'URL; Orioudh arabi/nicchia con conflitto noto disponibilita'
(InStock vs Sold Out) => segnali discordi = non pubblicabile.
Regole ferme: 403/429 stop + cooldown 6h, mai bypass; rate >=2s;
EUR esplicito; GTIN solo esplicito GS1-valido; spedizione non verificata
dichiarata (totale null, mai inventato); ordinamento mai influenzato.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlparse

GTIN_EXPLICIT_SOURCES = frozenset({"jsonld", "product_page_label", "feed", "api"})
REQUIRED = {"brand": "french avenue", "fragrance": "liquid brun",
            "concentration": "eau de parfum", "size_ml": 100}
DESTINATIONS = ("LU", "BE", "FR", "DE", "IT", "NL")

@dataclass(frozen=True)
class RetailerSpec:
    store_slug: str
    name: str
    hosts: frozenset
    notes: str = ""

SPECS = {
    "orioudh": RetailerSpec("orioudh", "Orioudh",
        frozenset({"orioudh.com", "www.orioudh.com"}),
        "Arabi/nicchia; conflitto disponibilita' noto: segnali concordi obbligatori."),
    "parfumcity-nl": RetailerSpec("parfumcity-nl", "Parfumcity",
        frozenset({"parfumcity.nl", "www.parfumcity.nl"}),
        "Censire assortimento/prezzi e valore vs retailer attivi prima di attivare."),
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
    variant = parse_qs(p.query).get("variant", [None])[0]
    if not variant or not str(variant).isdigit():
        r.append("shopify_variant_id_required")
    elif str(offer.get("variant_id") or variant) != str(variant):
        r.append("variant_id_mismatch")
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
    captured = _parse_ts(offer.get("captured_at"))
    if captured is None:
        r.append("captured_at_invalid")
    elif captured > now + timedelta(minutes=5):
        r.append("captured_at_future")
    elif now - captured >= timedelta(hours=24):
        r.append("offer_stale_24h")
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

def activation_blockers(store_slug: str, ev: ActivationEvidence,
                        proof: ProofResult) -> list[str]:
    if store_slug not in SPECS:
        return ["unknown_retailer"]
    b = []
    if ev.authorized_route not in {"feed", "api", "respectful_scraping_documented"}:
        b.append("authorized_route_missing")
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
