"""SEO pagine variante Fase 8: solo dati veri, freschi e verificati.

Regole ferme:
- Indicizzabile solo con >=1 offerta fresca (<24h) pubblicabile; altrimenti
  noindex e nessun prezzo in meta/structured data (niente prezzi stantii
  spacciati per attuali nei motori di ricerca).
- GTIN in structured data solo se presente e GS1-valido (check digit);
  mai inventato, mai da SKU/titolo.
- Totale con spedizione solo se verificata; altrimenti prezzo prodotto
  etichettato. Ordinamento/commisioni mai coinvolti.
- Contenuti generati solo da campi catalogo veri: nessun testo prodotto
  inventato.
"""
from __future__ import annotations

import re, unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from xml.sax.saxutils import escape

from .i18n import LANGUAGES, HREFLANG, normalize_language, t

FRESH = timedelta(hours=24)
CONCENTRATION_SLUG = {"eau de parfum": "eau-de-parfum", "eau de toilette": "eau-de-toilette",
                      "parfum": "parfum", "extrait de parfum": "extrait-de-parfum",
                      "eau de cologne": "eau-de-cologne"}

def slugify(text):
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

def variant_slug(variant):
    parts = [slugify(variant.get("brand")), slugify(variant.get("name")),
             CONCENTRATION_SLUG.get(str(variant.get("concentration", "")).lower(),
                                    slugify(variant.get("concentration")))]
    ml = variant.get("size_ml")
    if ml:
        parts.append(f"{int(ml)}ml")
    return "-".join(p for p in parts if p)

def variant_url(base_url, variant, language):
    lang = normalize_language(language)
    return f"{base_url.rstrip('/')}/{lang}/profumi/{variant_slug(variant)}"

def _dec(v):
    try:
        d = Decimal(str(v))
        return d if d > 0 else None
    except (InvalidOperation, ValueError):
        return None

def _fresh(offer, now):
    ts = offer.get("captured_at")
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(ts, datetime):
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return now - ts <= FRESH and ts <= now + timedelta(minutes=5)

def publishable_offers(offers, now=None):
    now = now or datetime.now(timezone.utc)
    out = []
    for o in offers or []:
        price = _dec(o.get("price"))
        if price and o.get("currency", "EUR") == "EUR" and _fresh(o, now) and o.get("url"):
            out.append({**o, "_price": price})
    return out

def gtin_valid(gtin):
    s = str(gtin or "").strip()
    if not s.isdigit() or len(s) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in s]
    check = digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == check

def seo_page(base_url, variant, offers, language="it", now=None):
    lang = normalize_language(language)
    fresh = publishable_offers(offers, now)
    in_stock = [o for o in fresh if o.get("availability") == "in_stock"]
    indexable = bool(fresh)
    title_bits = [variant.get("brand"), variant.get("name"), variant.get("concentration")]
    if variant.get("size_ml"):
        title_bits.append(f"{int(variant['size_ml'])} ml")
    name = " ".join(str(b) for b in title_bits if b)
    best = min(in_stock, key=lambda o: o["_price"], default=None)
    if best is not None:
        desc = f"{name}: {t(lang,'compare')} — {t(lang,'best_total')} {best['_price']:.2f} €"
        if best.get("total_includes_shipping"):
            desc += " (spedizione inclusa)" if lang == "it" else " (shipping incl.)"
    else:
        desc = f"{name}: {t(lang,'compare')}."
    page = {"language": lang, "canonical": variant_url(base_url, variant, lang),
            "title": f"{name} | ScentHunter", "description": desc,
            "indexable": indexable,
            "robots": "index,follow" if indexable else "noindex,follow",
            "hreflang": {HREFLANG[l]: variant_url(base_url, variant, l) for l in LANGUAGES},
            "structured_data": None}
    if indexable:
        prices = [o["_price"] for o in (in_stock or fresh)]
        sd = {"@context": "https://schema.org", "@type": "Product", "name": name,
              "brand": {"@type": "Brand", "name": variant.get("brand")},
              "offers": {"@type": "AggregateOffer", "priceCurrency": "EUR",
                         "lowPrice": f"{min(prices):.2f}", "highPrice": f"{max(prices):.2f}",
                         "offerCount": len(in_stock or fresh),
                         "availability": "https://schema.org/InStock" if in_stock
                                         else "https://schema.org/OutOfStock"}}
        if gtin_valid(variant.get("gtin")):
            sd["gtin13" if len(str(variant["gtin"])) == 13 else "gtin"] = str(variant["gtin"])
        page["structured_data"] = sd
    return page

def sitemap_xml(base_url, entries, now=None):
    """entries: [(variant, offers)] — solo indicizzabili, con hreflang."""
    urls = []
    for variant, offers in entries:
        page = seo_page(base_url, variant, offers, "it", now)
        if not page["indexable"]:
            continue
        fresh = publishable_offers(offers, now)
        lastmod = max(str(o["captured_at"])[:10] for o in fresh)
        alts = "".join(
            f'<xhtml:link rel="alternate" hreflang="{h}" href="{escape(u)}"/>'
            for h, u in page["hreflang"].items())
        urls.append(f"<url><loc>{escape(page['canonical'])}</loc>"
                    f"<lastmod>{lastmod}</lastmod>{alts}</url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">'
            + "".join(urls) + "</urlset>")
