"""Fase 1: prezzo/ml e totale con spedizione, solo dati verificati.

Regole ferme: mai inventare spedizione. Se non verificata per
retailer+Paese destinazione, total=None e label esplicita.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
MILLI = Decimal("0.001")

def _dec(v) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except Exception:
        return None
    return d if d.is_finite() and d > 0 else None

def price_per_ml(price, size_ml) -> str | None:
    p, s = _dec(price), _dec(size_ml)
    if p is None or s is None:
        return None
    return str((p / s).quantize(MILLI, rounding=ROUND_HALF_UP))

@dataclass(frozen=True)
class ShippingRule:
    store_slug: str
    destination: str  # ISO2, "*" = solo soglia gratis verificata ovunque
    cost: Decimal | None  # None = solo soglia gratis verificata
    free_from: Decimal | None
    source_url: str
    verified_on: str
    free_strict: bool = False  # True: gratis solo sopra free_from (>), non >=

# Valori verificati da screenshot Piero 2026-12-12 (ARCHITETTURA.md).
# Easycosmetic (Versand ins Ausland): AT 4,99; Benelux/FR 7,99; IT 9,99.
# Sabina: GLS-EU 7,50 sotto 39, gratis sopra 39 (opzione piu' economica;
# DHL-EUR 11,95 non usata nel totale). Destinazioni EU target + ES.
# Parfumzentrum sotto 99: DE 4,99, LU 9,99, FR 10,99, BE/NL 12,20, IT 12,90;
# gratis >=99 ovunque (regola "*": sotto soglia resta non verificata
# per destinazioni senza costo noto). NL 12,20 screenshot Piero 2026-12-12.
def _rules(store, costs: dict, free_from=None, url="", free_strict=False):
    return tuple(
        ShippingRule(store, dest, Decimal(cost),
                     Decimal(free_from) if free_from else None,
                     url, "2026-12-12", free_strict)
        for dest, cost in costs.items())

VERIFIED_RULES: tuple[ShippingRule, ...] = (
    *_rules("easycosmetic-de",
            {"AT": "4.99", "LU": "7.99", "BE": "7.99", "NL": "7.99",
             "FR": "7.99", "IT": "9.99"},
            url="https://www.easycosmetic.de/"),
    *_rules("sabina-es",
            {d: "7.50" for d in ("ES", "LU", "BE", "FR", "DE", "IT", "NL")},
            free_from="39.00", url="https://www.sabina.com/",
            free_strict=True),
    *_rules("parfumzentrum-de",
            {"DE": "4.99", "LU": "9.99", "FR": "10.99", "BE": "12.20",
             "IT": "12.90", "NL": "12.20"},
            free_from="99.00", url="https://www.parfum-zentrum.de/"),
    ShippingRule("parfumzentrum-de", "*", None, Decimal("99.00"),
                 "https://www.parfum-zentrum.de/", "2026-12-12"),
)

def shipping_for(store_slug: str, destination: str, price,
                 offer_shipping_cost=None) -> dict:
    """offer_shipping_cost: costo già verificato sull'offerta (DB), priorità."""
    p = _dec(price)
    if offer_shipping_cost is not None:
        c = Decimal(str(offer_shipping_cost))
        if c.is_finite() and c >= 0 and p is not None:
            return {"shipping_cost": str(c.quantize(CENT)),
                    "total_price": str((p + c).quantize(CENT)),
                    "shipping_status": "verified_offer"}
    dest = (destination or "").upper()
    # Regola destinazione esatta prima della wildcard "*" (solo gratis).
    rules = sorted(VERIFIED_RULES, key=lambda r: r.destination == "*")
    for rule in rules:
        if rule.store_slug == store_slug and rule.destination in (dest, "*") and p is not None:
            free = rule.free_from is not None and (
                p > rule.free_from if rule.free_strict else p >= rule.free_from)
            if free:
                return {"shipping_cost": "0.00", "total_price": str(p.quantize(CENT)),
                        "shipping_status": "verified_free_threshold",
                        "shipping_source": rule.source_url}
            if rule.cost is not None:
                return {"shipping_cost": str(rule.cost),
                        "total_price": str((p + rule.cost).quantize(CENT)),
                        "shipping_status": "verified_rule",
                        "shipping_source": rule.source_url}
            break
    return {"shipping_cost": None, "total_price": None,
            "shipping_status": "unverified",
            "shipping_label": "spedizione non verificata"}

def enrich_offer(offer: dict, store_slug: str, destination: str = "LU") -> dict:
    out = dict(offer)
    out["price_per_ml"] = price_per_ml(offer.get("price"), offer.get("size_ml"))
    out.update(shipping_for(store_slug, destination, offer.get("price"),
                            offer.get("shipping_cost")))
    out["destination_country"] = (destination or "").upper()
    return out


# --- Selettore Paese (Fase 1/7) ---
SUPPORTED_COUNTRIES = ("LU", "BE", "FR", "DE", "IT", "NL")
COUNTRY_NAMES = {"LU": "Lussemburgo", "BE": "Belgio", "FR": "Francia",
                 "DE": "Germania", "IT": "Italia", "NL": "Paesi Bassi"}
DEFAULT_COUNTRY = "LU"

def normalize_country(value) -> str:
    """Paese supportato o default LU. Mai fidarsi di input libero."""
    code = str(value or "").strip().upper()[:2]
    return code if code in SUPPORTED_COUNTRIES else DEFAULT_COUNTRY

def detect_country(headers=None, accept_language=None) -> str:
    """Rilevamento approssimativo prima visita: header geo CDN se presente,
    altrimenti regione di Accept-Language (es. fr-LU, de-DE). Solo hint:
    la scelta utente salvata sul dispositivo ha sempre priorita'."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    for key in ("cf-ipcountry", "x-vercel-ip-country", "x-country-code"):
        if h.get(key, "").upper() in SUPPORTED_COUNTRIES:
            return h[key].upper()
    lang = accept_language or h.get("accept-language", "")
    for part in str(lang).split(","):
        tag = part.split(";")[0].strip()
        if "-" in tag:
            region = tag.rsplit("-", 1)[-1].upper()
            if region in SUPPORTED_COUNTRIES:
                return region
    return DEFAULT_COUNTRY

def offer_sort_key(offer: dict):
    """Ordinamento per totale reale; spedizione non verificata in coda
    (mai totale inventato), poi prezzo prodotto."""
    total = offer.get("total_price")
    return (total is None,
            float(total) if total is not None else float("inf"),
            float(offer.get("price") or "inf"),
            offer.get("store") or "")

def sort_offers_by_total(offers: list) -> list:
    return sorted(offers, key=offer_sort_key)
