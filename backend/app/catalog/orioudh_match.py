"""Diagnosi matching Shopify (Orioudh/Perfumemarket): logica pura.

Problema misurato 13 Dec 2026: Orioudh 1172 proposte, 1 promossa
(Liquid Brun). Campione pagina 1 (250 prodotti) contro catalogo
centrale locale (61 brand, 1389 prodotti, 516 varianti, solo 328
prodotti con varianti):
- 158/250 vendor fuori catalogo (Fragrance World, Paris Corner,
  Maison Asrar, Gulf Orchid, Arabiyat Prestige...);
- 92/250 vendor in catalogo, di cui 61 fragranza fuori catalogo;
- 29/250 fragranza esatta, 13 senza variante, 16 con size match.
Quindi il collo principale NON e' il fetch: e' catalogo centrale
piccolo/designer contro assortimento arabo/nicchia Orioudh, piu'
perdite di parsing (Extract/Extrait de Perfume -> Parfum generico,
suffissi concentrazione/formato nel nome fragranza) e promozione
silenziosa (bool senza motivo: impossibile distinguere
brand/fragranza/variante/concentrazione dai ledger).

Questo modulo:
1. estrae il nome fragranza pulito dai titoli Shopify
   ("X by Brand - Men Perfume - EDP - 100 ml", "Brand X 100ml EDP - Men",
   "X Eau de Parfum 100ml by Brand ...");
2. normalizza concentrazioni inclusi typo retailer
   (Extract de parfum / Extrait de Perfume -> Extrait);
3. classifica ogni proposta non promossa con un motivo esatto
   contro un indice catalogo iniettato (niente DB qui);
4. raggruppa i non-match con identita' esplicita in candidati
   catalogo (coda revisione/seed), mai creazione automatica;
5. valuta Perfumemarket: SKU = UPC/GTIN GS1-valido (provato su
   campione: pagina Liquid Brun UPC 6290360375694 == sku JSON,
   250/250 SKU pagina 1 GS1-validi), filtro tipo Perfume.
Gate invariati: nessuna offerta inventata, GTIN solo se esplicito
e GS1-valido con evidenza store datata, mai bypass.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

_CONC_PATTERNS = [
    (re.compile(r"extrait\s+de\s+parfum|extract\s+de\s+parfum|"
                r"extrait\s+de\s+perfume|extraits?\b", re.I), "Extrait"),
    (re.compile(r"eau\s+de\s+parfum\s+intense|\bedp\s+intense\b", re.I),
     "EDP Intense"),
    (re.compile(r"eau\s+de\s+toilette\s+intense|\bedt\s+intense\b", re.I),
     "EDT Intense"),
    (re.compile(r"eau\s+de\s+parfum|\bedp\b", re.I), "EDP"),
    (re.compile(r"eau\s+de\s+toilette|\bedt\b", re.I), "EDT"),
    (re.compile(r"eau\s+de\s+cologne|\bedc\b", re.I), "EDC"),
    (re.compile(r"\bparfum\b", re.I), "Parfum"),
]

_SUFFIX = re.compile(
    r"\s*[-–—]?\s*(men|women|unisex|homme|femme|uomo|donna)?\s*"
    r"(perfume|parfum|fragrance|profumo)?\s*$", re.I)
_SIZE_TAIL = re.compile(r"\s*[-–—]?\s*\d+(?:[.,]\d+)?\s*ml\b.*$", re.I)


def normalize_text(value) -> str:
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = s.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def normalize_concentration(text) -> str | None:
    """Concentrazione canonica da testo esplicito, typo inclusi.

    Specifiche vincono sul generico Parfum; due specifiche diverse
    = ambiguo (None), mai indovinare.
    """
    found = {c for rx, c in _CONC_PATTERNS if rx.search(str(text or ""))}
    if len(found) > 1:
        found.discard("Parfum")
    # EDP Intense contiene EDP: tieni solo la piu' specifica
    if "EDP Intense" in found:
        found.discard("EDP")
    if "EDT Intense" in found:
        found.discard("EDT")
    return found.pop() if len(found) == 1 else None


def extract_fragrance_name(title, vendor) -> str:
    """Nome fragranza pulito da titolo Shopify, niente inferito.

    Formati reali:
    - "Liquid Brun by French Avenue - Men Perfume - EDP - 100 ml"
    - "Elaf Fleur Eau de Parfum 100ml by Arabiyat Prestige - ..."
    - "French Avenue Liquid Brun 100ml EDP - Men" (Perfumemarket)
    - "Odyssey Mandarin Sky by Armaf - Men Perfume - EDP- 100 ml"
    Ritorna "" se non resta un nome (identita' incompleta).
    """
    t = str(title or "").strip()
    v = str(vendor or "").strip()
    if not t:
        return ""
    if v:
        m = re.split(r"\s+by\s+" + re.escape(v) + r"\b", t, flags=re.I)
        if len(m) > 1:
            t = m[0].strip()
        elif normalize_text(t).startswith(normalize_text(v) + " "):
            # prefisso brand: taglia le parole del vendor dal titolo
            t = " ".join(t.split()[len(v.split()):]).strip()
    # taglia coda formato/concentrazione/gender in qualsiasi ordine
    for _ in range(4):
        prev = t
        t = _SIZE_TAIL.sub("", t).strip(" -–—")
        for rx, _c in _CONC_PATTERNS:
            t = rx.sub("", t).strip(" -–—")
        t = _SUFFIX.sub("", t).strip(" -–—")
        if t == prev:
            break
    return re.sub(r"\s+", " ", t).strip(" -–—")


def gs1_valid(value) -> bool:
    s = str(value or "").strip()
    if not s.isdigit() or len(s) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in s]
    total = sum(d * (3 if i % 2 == 0 else 1)
                for i, d in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == digits[-1]


def classify_unmatched(prop, catalog_index) -> str:
    """Motivo esatto di non-match contro indice catalogo iniettato.

    catalog_index: {(brand_norm, fragrance_norm): [variant dict
    {concentration, size_ml}, ...]} piu' set brand in
    catalog_index['__brands__'] (opzionale).
    prop: oggetto/dict con vendor, title, concentration, size_ml.
    """
    get = (lambda k: prop.get(k)) if isinstance(prop, dict) \
        else (lambda k: getattr(prop, k, None))
    vendor, title = get("vendor"), get("title")
    fragrance = extract_fragrance_name(title, vendor)
    if not vendor or not fragrance:
        return "incomplete_identity"
    brands = catalog_index.get("__brands__")
    if brands is not None and normalize_text(vendor) not in brands:
        return "brand_not_in_catalog"
    variants = catalog_index.get(
        (normalize_text(vendor), normalize_text(fragrance)))
    if variants is None:
        return "fragrance_not_in_catalog"
    if not variants:
        return "catalog_product_no_variant"
    conc = normalize_concentration(get("concentration")) or \
        normalize_concentration(title)
    size = get("size_ml")
    same_size = [v for v in variants
                 if size is not None and float(v.get("size_ml") or -1)
                 == float(size)]
    if not same_size:
        return "variant_size_not_in_catalog"
    if conc and not any(
            normalize_concentration(v.get("concentration")) == conc
            for v in same_size):
        return "variant_concentration_mismatch"
    return "matchable"  # il gate DB deve promuovere; se no, e' un bug


def catalog_candidates(props, catalog_index, *, min_count=1):
    """Coda candidati seed da non-match con identita' esplicita.

    Raggruppa per (brand, fragranza, concentrazione, formato):
    stessa identita' vista N volte = candidato forte. Nessuna
    creazione automatica: revisione/seed controllato a valle,
    duplicati evitati da chiave normalizzata.
    """
    groups = {}
    for prop in props:
        reason = classify_unmatched(prop, catalog_index)
        if reason not in ("brand_not_in_catalog",
                          "fragrance_not_in_catalog",
                          "catalog_product_no_variant",
                          "variant_size_not_in_catalog"):
            continue
        get = (lambda k: prop.get(k)) if isinstance(prop, dict) \
            else (lambda k: getattr(prop, k, None))
        fragrance = extract_fragrance_name(get("title"), get("vendor"))
        conc = normalize_concentration(get("concentration")) or \
            normalize_concentration(get("title"))
        if not fragrance or not conc or not get("size_ml"):
            continue
        key = (normalize_text(get("vendor")), normalize_text(fragrance),
               conc, float(get("size_ml")))
        g = groups.setdefault(key, {
            "brand": get("vendor"), "fragrance": fragrance,
            "concentration": conc, "size_ml": float(get("size_ml")),
            "reason": reason, "count": 0, "examples": []})
        g["count"] += 1
        if len(g["examples"]) < 3:
            g["examples"].append(get("title"))
    out = [g for g in groups.values() if g["count"] >= min_count]
    return sorted(out, key=lambda g: (-g["count"], g["brand"],
                                      g["fragrance"]))


def reason_counts(props, catalog_index) -> dict:
    return dict(Counter(classify_unmatched(p, catalog_index)
                        for p in props))


def perfumemarket_assessment(products) -> dict:
    """Valutazione campione Perfumemarket products.json (pura).

    Pagina 1 reale 13 Dec 2026: 250 prodotti, solo 20 tipo Perfume
    (resto skincare/haircare/body), Liquid Brun 30,99 EUR presente,
    SKU 250/250 GS1-validi e UPC esplicito in pagina = SKU.
    Quindi: utile come retailer GTIN-first SOLO filtrando
    product_type=Perfume; senza filtro inquina il catalogo.
    """
    total = len(products or [])
    perfume = [p for p in products or []
               if normalize_text(p.get("product_type")) == "perfume"]
    skus = [str(v.get("sku") or "") for p in products or []
            for v in p.get("variants") or []]
    return {
        "products": total,
        "perfume_type": len(perfume),
        "perfume_share": (len(perfume) / total) if total else 0.0,
        "sku_present": sum(1 for s in skus if s),
        "sku_gs1_valid": sum(1 for s in skus if gs1_valid(s)),
        "liquid_brun": any("liquid brun" in normalize_text(p.get("title"))
                           for p in perfume),
        "verdict": ("gtin_first_filtered_perfume_only"
                    if perfume and skus and
                    all(gs1_valid(s) for s in skus if s)
                    else "not_proven"),
    }
