"""Connettore feed generico Fase 2 — CSV / XML / JSON (API).

Un solo normalizzatore per feed affiliati (Awin, CJ, Google Shopping,
feed diretto retailer): righe grezze -> offerte staging con gli stessi
gate del resto di ScentHunter.

Regole ferme:
- GTIN solo da campo esplicito e GS1 valido; mai da SKU/titolo, mai inventato.
- Prezzo solo con valuta esplicita EUR e > 0; niente conversioni inventate.
- Freschezza: feed <= 24h, API <= 12h (come Notino API.SH); oltre = non
  pubblicabile, con motivo nel ledger.
- Link affiliato separato dal link prodotto e dichiarato; la commissione
  CPA e' metadato contabile e NON entra mai nell'ordinamento.
- Nessun bypass: questo modulo parsa payload gia' scaricati da una via
  autorizzata (account publisher / API con termini confermati).
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

MAX_AGE = {"feed": timedelta(hours=24), "api": timedelta(hours=12)}

# Alias campi: Awin / CJ / Google Merchant / feed diretti (IT/DE/FR/ES/NL).
ALIASES: dict[str, tuple[str, ...]] = {
    "external_id": ("id", "product_id", "sku", "merchant_product_id", "aw_product_id", "item_id"),
    "title": ("title", "name", "product_name", "produktname", "nom", "nombre"),
    "brand": ("brand", "manufacturer", "marke", "marque", "marca"),
    "gtin": ("gtin", "ean", "barcode", "gtin13", "gtin12", "gtin8", "upc"),
    "price": ("price", "sale_price", "search_price", "preis", "prix", "precio"),
    "currency": ("currency", "price_currency", "waehrung", "devise", "moneda"),
    "availability": ("availability", "in_stock", "stock_status", "verfuegbarkeit", "disponibilite"),
    "url": ("link", "url", "product_url", "deeplink", "merchant_deep_link"),
    "affiliate_url": ("affiliate_url", "aw_deep_link", "tracking_url", "click_url"),
    "image_url": ("image_link", "image_url", "merchant_image_url", "aw_image_url"),
    "shipping_cost": ("shipping", "shipping_cost", "delivery_cost", "versandkosten", "frais_port"),
    "commission_rate": ("commission_rate", "commission", "cpa_rate"),
    "updated_at": ("updated_at", "last_updated", "provider_fetched_at", "date_updated"),
}

_IN_STOCK = {"in stock", "instock", "in_stock", "available", "yes", "true", "1",
             "auf lager", "en stock", "disponible", "op voorraad"}
_OUT_STOCK = {"out of stock", "outofstock", "out_of_stock", "unavailable", "no",
              "false", "0", "ausverkauft", "rupture", "agotado", "uitverkocht"}


def gs1_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        return False
    total = sum(int(ch) * (3 if i % 2 == 0 else 1)
                for i, ch in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == int(digits[-1])


def _norm_key(k: str) -> str:
    k = k.strip().lower()
    k = re.sub(r"^\{[^}]+\}", "", k)          # namespace XML {ns}tag
    k = k.split(":")[-1]                       # g:price -> price
    return re.sub(r"[^a-z0-9]+", "_", k).strip("_")


def _pick(row: dict[str, Any], field: str) -> Any:
    for alias in ALIASES[field]:
        v = row.get(alias)
        if v is not None and str(v).strip() != "":
            return v
    return None


def parse_price(value: Any) -> tuple[Decimal | None, str | None]:
    """'33,20 €' / '33.20 EUR' / 'EUR 33.20' -> (Decimal, 'EUR').

    Valuta assente -> (prezzo, None): il gate rifiutera', mai indovinare.
    """
    if value is None:
        return None, None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)), None
    s = str(value).strip()
    currency = "EUR" if ("€" in s or re.search(r"\bEUR\b", s, re.I)) else None
    m = re.search(r"\d[\d\s.,]*", s)
    if not m:
        return None, currency
    num = m.group(0).replace("\u00a0", "").replace(" ", "")
    if "," in num and "." in num:            # 1.234,56 (EU) o 1,234.56 (US)
        num = num.replace(".", "").replace(",", ".") if num.rfind(",") > num.rfind(".") \
            else num.replace(",", "")
    elif "," in num:
        num = num.replace(",", ".")
    try:
        return Decimal(num), currency
    except InvalidOperation:
        return None, currency


def _availability(value: Any) -> str | None:
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in _IN_STOCK:
        return "in_stock"
    if v in _OUT_STOCK:
        return "out_of_stock"
    return None


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalize_row(raw: dict[str, Any], *, retailer_id: str, source: str,
                  captured_at: datetime) -> dict[str, Any]:
    """Riga grezza -> offerta staging + esito gate (mai eccezioni sui dati)."""
    row = {_norm_key(str(k)): v for k, v in raw.items()}
    price, price_currency = parse_price(_pick(row, "price"))
    currency = (_pick(row, "currency") or price_currency or "")
    currency = str(currency).strip().upper() or None
    shipping, _ = parse_price(_pick(row, "shipping_cost"))
    gtin_raw = _pick(row, "gtin")
    gtin_digits = re.sub(r"[\s-]", "", str(gtin_raw).strip()) if gtin_raw else ""
    gtin = gtin_digits if gs1_valid(gtin_digits) else None
    provider_ts = _parse_ts(_pick(row, "updated_at"))
    commission, _ = parse_price(_pick(row, "commission_rate"))

    offer = {
        "retailer_id": retailer_id,
        "source": source,                       # "feed" | "api"
        "external_id": (str(_pick(row, "external_id")).strip()
                        if _pick(row, "external_id") else None),
        "title": _pick(row, "title"),
        "brand": _pick(row, "brand"),
        "gtin": gtin,                           # None se assente/invalido
        "price": str(price) if price is not None else None,
        "currency": currency,
        "currency_explicit": currency is not None,
        "availability": _availability(_pick(row, "availability")),
        "url": _pick(row, "url"),
        "affiliate_url": _pick(row, "affiliate_url"),
        "affiliate_declared": bool(_pick(row, "affiliate_url")),
        "image_url": _pick(row, "image_url"),
        "shipping_cost": str(shipping) if shipping is not None else None,
        "commission_rate": str(commission) if commission is not None else None,
        "captured_at": captured_at,
        "provider_fetched_at": provider_ts,
    }
    offer["gate_reasons"] = gate_reasons(offer, now=captured_at)
    offer["publishable"] = not offer["gate_reasons"]
    return offer


def gate_reasons(offer: dict[str, Any], *, now: datetime) -> list[str]:
    """Stessi gate di pubblicazione del catalogo; motivi per il ledger."""
    reasons: list[str] = []
    if not offer.get("external_id"):
        reasons.append("missing_external_id")
    if not offer.get("title"):
        reasons.append("missing_title")
    price = offer.get("price")
    if price is None or Decimal(price) <= 0:
        reasons.append("invalid_price")
    if offer.get("currency") != "EUR" or not offer.get("currency_explicit"):
        reasons.append("currency_not_explicit_eur")
    url = str(offer.get("url") or offer.get("affiliate_url") or "")
    if not url.startswith(("http://", "https://")):
        reasons.append("invalid_url")
    if offer.get("availability") is None:
        reasons.append("availability_unknown")
    # Freschezza: API usa provider_fetched_at (<=12h), feed captured_at (<=24h).
    max_age = MAX_AGE.get(offer.get("source", "feed"), MAX_AGE["feed"])
    ts = offer.get("provider_fetched_at") if offer.get("source") == "api" else None
    ts = ts or offer.get("captured_at")
    if ts is None or now - ts > max_age:
        reasons.append("stale_offer")
    return reasons


def sort_offers(offers: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ordinamento per costo totale reale. Commissione CPA MAI considerata."""
    def key(o: dict[str, Any]):
        price = Decimal(o["price"]) if o.get("price") else Decimal("Infinity")
        ship = Decimal(o["shipping_cost"]) if o.get("shipping_cost") else None
        total = price + ship if ship is not None else None
        return (0, total, price) if total is not None else (1, price, price)
    return sorted(offers, key=key)


def dedupe(offers: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Una riga per retailer+external_id: vince la piu' fresca."""
    best: dict[tuple, dict] = {}
    for o in offers:
        k = (o.get("retailer_id"), o.get("external_id"))
        cur = best.get(k)
        if cur is None or (o.get("captured_at") or datetime.min.replace(tzinfo=timezone.utc)) >= \
                (cur.get("captured_at") or datetime.min.replace(tzinfo=timezone.utc)):
            best[k] = o
    return list(best.values())


# --- Parser payload (gia' scaricati da via autorizzata) --------------------

def parse_csv(text: str) -> list[dict[str, Any]]:
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [dict(r) for r in csv.DictReader(io.StringIO(text), dialect=dialect)]


def parse_xml(text: str) -> list[dict[str, Any]]:
    """RSS/Google (channel/item, g:*) e XML piatto (product/item/offer)."""
    root = ET.fromstring(text)
    rows = []
    for item in root.iter():
        if _norm_key(item.tag) in ("item", "product", "offer", "entry"):
            row = {_norm_key(c.tag): (c.text or "").strip()
                   for c in item if len(c) == 0 and c.text}
            if row:
                rows.append(row)
    return rows


def parse_json(text: str) -> list[dict[str, Any]]:
    data = json.loads(text)
    if isinstance(data, dict):
        for key in ("products", "items", "offers", "results", "data"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    return data if isinstance(data, list) else []


PARSERS = {"csv": parse_csv, "xml": parse_xml, "json": parse_json}


def ingest(payload: str, *, fmt: str, retailer_id: str, source: str = "feed",
           captured_at: datetime | None = None) -> dict[str, Any]:
    """Payload -> {offers, publishable, rejected[{external_id, reasons}]}."""
    captured_at = captured_at or datetime.now(timezone.utc)
    rows = PARSERS[fmt](payload)
    offers = dedupe(normalize_row(r, retailer_id=retailer_id, source=source,
                                  captured_at=captured_at) for r in rows)
    return {
        "retailer_id": retailer_id,
        "rows_read": len(rows),
        "offers": offers,
        "publishable": [o for o in offers if o["publishable"]],
        "rejected": [{"external_id": o["external_id"], "reasons": o["gate_reasons"]}
                     for o in offers if not o["publishable"]],
        "with_gtin": sum(1 for o in offers if o["gtin"]),
    }
