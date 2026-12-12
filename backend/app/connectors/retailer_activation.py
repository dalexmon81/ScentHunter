"""Fase 3/4: registro attivazione Orioudh/Parfumcity/Perfumemarket.

Nessuna attivazione automatica: store resta inattivo finche' TUTTI i gate
sono provati (via autorizzata, robots/termini, prova live, spedizioni
censite o dichiarate non verificate). Nessun bypass protezioni.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

DESTINATIONS = ("LU","BE","FR","DE","IT","NL")

@dataclass(frozen=True)
class RetailerSpec:
    store_slug: str
    name: str
    hosts: frozenset
    shopify_variant_id: bool = False
    notes: str = ""

SPECS = {
 "orioudh": RetailerSpec("orioudh","Orioudh",frozenset({"orioudh.com","www.orioudh.com"}),True,
   "Arabi/nicchia. Conflitto noto Liquid Brun: InStock pagina vs Sold Out: disponibilita' ambigua = non pubblicabile."),
 "parfumcity-nl": RetailerSpec("parfumcity-nl","Parfumcity",frozenset({"parfumcity.nl","www.parfumcity.nl"}),True,
   "Censire assortimento/prezzi e valore vs attivi prima di attivare."),
 "perfumemarket": RetailerSpec("perfumemarket","Perfumemarket",
   frozenset({"perfumemarket.eu","www.perfumemarket.eu","perfumemarket.nl","www.perfumemarket.nl"}),False,
   "Liquid Brun 30,99 visto in stock con store inattivo (2026-12-11): ri-verificare live, non e' prova attuale."),
}

def validate_product_url(store_slug: str, url: str) -> list[str]:
    spec = SPECS.get(store_slug)
    if spec is None: return ["unknown_retailer"]
    p = urlparse(url or "")
    reasons=[]
    if p.scheme != "https": reasons.append("not_https")
    if p.hostname not in spec.hosts: reasons.append("host_not_allowlisted")
    if spec.shopify_variant_id and not parse_qs(p.query).get("variant"):
        reasons.append("variant_id_required")
    return reasons

@dataclass
class ActivationEvidence:
    authorized_route: str|None = None      # feed|api|respectful_scraping_documented
    robots_terms_checked_on: str|None = None
    live_proof_on: str|None = None         # data prova Liquid Brun + campione
    live_proof_offers: int = 0
    shipping_census_complete: bool = False # o unverified dichiarato in scheda
    shipping_unverified_declared: bool = False
    rate_limit_seconds: float = 2.0
    blocked_cooldown_hours: float = 6.0

def activation_blockers(store_slug: str, ev: ActivationEvidence) -> list[str]:
    if store_slug not in SPECS: return ["unknown_retailer"]
    b=[]
    if ev.authorized_route not in {"feed","api","respectful_scraping_documented"}:
        b.append("authorized_route_missing")
    if not ev.robots_terms_checked_on: b.append("robots_terms_not_checked")
    if not ev.live_proof_on or ev.live_proof_offers < 1: b.append("live_proof_missing")
    if not (ev.shipping_census_complete or ev.shipping_unverified_declared):
        b.append("shipping_census_missing")
    if ev.rate_limit_seconds < 2.0: b.append("rate_limit_too_fast")
    if ev.blocked_cooldown_hours < 6.0: b.append("cooldown_too_short")
    return b

def can_activate(store_slug: str, ev: ActivationEvidence) -> bool:
    return not activation_blockers(store_slug, ev)

def availability_gate(signals: list[str|None]) -> str|None:
    """Segnali concordi richiesti; conflitto (es. Orioudh) = None."""
    vals={s for s in signals if s in {"in_stock","out_of_stock"}}
    return vals.pop() if len(vals)==1 else None
