"""View-model scheda: totale/prezzo-ml/storico localizzati, logica pura.
Mai inventare: totale None se spedizione non verificata, prezzo/ml None
se formato ignoto, grafico solo >=3 giorni veri (history_summary)."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation

LANGS = ("it", "fr", "de", "en", "nl")
COUNTRY_DEFAULT_LANGUAGE = {"LU":"fr","BE":"fr","FR":"fr","DE":"de","IT":"it","NL":"nl"}
STRINGS = {
 "it": {"total":"Totale","shipping":"spedizione","free":"gratis","unverified":"spedizione non verificata","oos":"esaurito"},
 "fr": {"total":"Total","shipping":"livraison","free":"gratuite","unverified":"livraison non vérifiée","oos":"rupture de stock"},
 "de": {"total":"Gesamt","shipping":"Versand","free":"gratis","unverified":"Versand nicht verifiziert","oos":"ausverkauft"},
 "en": {"total":"Total","shipping":"shipping","free":"free","unverified":"shipping not verified","oos":"out of stock"},
 "nl": {"total":"Totaal","shipping":"verzendkosten","free":"gratis","unverified":"verzendkosten niet geverifieerd","oos":"uitverkocht"},
}

def normalize_language(value, country=None):
    if isinstance(value, str):
        v = value.strip().lower().replace("_","-").split("-")[0]
        if v in LANGS: return v
    if isinstance(country, str):
        return COUNTRY_DEFAULT_LANGUAGE.get(country.strip().upper(), "it")
    return "it"

def _dec(v):
    try: return Decimal(str(v))
    except (InvalidOperation, ValueError): return None

def offer_view(offer, language="it", country=None):
    lang = normalize_language(language, country); t = STRINGS[lang]
    price, size = _dec(offer.get("price")), _dec(offer.get("size_ml"))
    per_ml = offer.get("price_per_ml")
    if per_ml is None and price is not None and price > 0 and size and size > 0:
        per_ml = str((price/size).quantize(Decimal("0.01")))
    total, ship = offer.get("total_price"), offer.get("shipping_cost")
    if total is not None and ship is not None:
        label = f"{t['total']} {total} € ({t['shipping']} {'gratis' if str(ship)=='0.00' else str(ship)+' €'})" \
            if lang=="it" else f"{t['total']} {total} € ({t['shipping']} {t['free'] if str(ship)=='0.00' else str(ship)+' €'})"
    else:
        total, label = None, offer.get("shipping_label") or t["unverified"]
    return {"retailer": offer.get("retailer") or offer.get("store"),
            "price": offer.get("price"), "price_per_ml": per_ml,
            "total_price": total, "shipping_cost": ship if total else None,
            "total_label": label, "in_stock": offer.get("in_stock"),
            "availability_label": None if offer.get("in_stock") else t["oos"],
            "language": lang}

def card_view(product, offers, history, language="it", country=None):
    lang = normalize_language(language, country)
    views = [offer_view(o, lang) for o in offers]
    # Ordinamento per totale reale; non verificati in coda. Commissioni mai.
    views.sort(key=lambda v: (v["total_price"] is None,
                              _dec(v["total_price"]) or Decimal("Infinity")))
    show = bool(history and history.get("show_chart")
                and len(history.get("series") or []) >= 3)
    return {"product": product, "offers": views, "language": lang,
            "country": (country or "").upper() or None,
            "history": {"show_chart": show,
                        "series": history.get("series") if show else [],
                        "points": (history or {}).get("points", 0)}}
