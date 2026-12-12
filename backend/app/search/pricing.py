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
    destination: str  # ISO2
    cost: Decimal | None  # None = solo soglia gratis verificata
    free_from: Decimal | None
    source_url: str
    verified_on: str

# Solo valori visti su pagine retailer (2026-12-12).
# Parfumzentrum: scheda prodotto "Versand ab 4,99 €, gratis ab 99 € (nur DE)".
# Sabina: banner retailer "Envío gratis en pedidos superiores a 39€"
# (costo base NON verificato su pagina retailer -> cost=None).
# Easycosmetic: nessun valore verificato -> nessuna regola.
VERIFIED_RULES: tuple[ShippingRule, ...] = (
    ShippingRule("parfumzentrum-de", "DE", Decimal("4.99"), Decimal("99.00"),
                 "https://www.parfum-zentrum.de/", "2026-12-12"),
    ShippingRule("sabina-es", "ES", None, Decimal("39.00"),
                 "https://www.sabina.com/", "2026-12-12"),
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
    for rule in VERIFIED_RULES:
        if rule.store_slug == store_slug and rule.destination == dest and p is not None:
            if rule.free_from is not None and p >= rule.free_from:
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
