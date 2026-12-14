"""Espansione catalogo arabo controllata: logica pura, niente DB/fetch.

Contesto 13 Dec 2026: Orioudh Shopify 1172 proposte, 1 promossa.
Collo = catalogo centrale (61 brand, 516 varianti) contro
assortimento arabo (Fragrance World, Paris Corner, Maison Asrar,
Gulf Orchid, Arabiyat Prestige... fuori catalogo). Perfumemarket
Shopify: SKU = GTIN GS1-valido provato (UPC pagina Liquid Brun
6290360375694 == SKU JSON), ma solo ~20/250 prodotti tipo Perfume.

Regole di espansione (mai creazione automatica indiscriminata):
- Tier A (seedabile): identita' esplicita completa (brand,
  fragranza, concentrazione, formato) E (GTIN GS1-valido da
  Perfumemarket tipo Perfume OPPURE stessa identita' vista da
  >=2 retailer distinti).
- Tier B (coda revisione): identita' completa da un solo retailer
  senza GTIN (tipico Orioudh). NON seedato: aspetta secondo
  retailer, GTIN o revisione umana registrata.
- Rifiuti: identita' incompleta, tipo non-Perfume su
  Perfumemarket, GTIN invalido, conflitti (stesso GTIN su due
  identita', stessa identita' con due GTIN), gia' in catalogo.
- Output nel formato supplementale esistente
  (products/variants, come bplatz_verified_catalog_additions.json):
  il seed esistente lo fonde, product_catalog.json invariato.
- Batch limitato (default 200, clamp 500), ID deterministici,
  evidenza (retailer, URL, GTIN) registrata per ogni aggiunta.
Gate invariati: nessuna offerta/prezzo qui, solo identita'
catalogo; promozione offerte resta ai gate esistenti.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict

try:
    from app.catalog.normalization import (
        build_identity,
        extract_format_flags,
    )
except ModuleNotFoundError:
    from backend.app.catalog.normalization import (
        build_identity,
        extract_format_flags,
    )

CONC_LONG = {
    "EDP": "Eau de Parfum", "EDT": "Eau de Toilette",
    "EDC": "Eau de Cologne", "EDP Intense": "Eau de Parfum Intense",
    "EDT Intense": "Eau de Toilette Intense",
    "Extrait": "Extrait de Parfum", "Parfum": "Parfum",
}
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
MAX_BATCH = 500


def normalize_text(value) -> str:
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = s.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def normalize_concentration(text) -> str | None:
    found = {c for rx, c in _CONC_PATTERNS if rx.search(str(text or ""))}
    if len(found) > 1:
        found.discard("Parfum")
    if "EDP Intense" in found:
        found.discard("EDP")
    if "EDT Intense" in found:
        found.discard("EDT")
    return found.pop() if len(found) == 1 else None


def extract_fragrance_name(title, vendor) -> str:
    t = str(title or "").strip()
    v = str(vendor or "").strip()
    if not t:
        return ""
    if v:
        m = re.split(r"\s+by\s+" + re.escape(v) + r"\b", t, flags=re.I)
        if len(m) > 1:
            t = m[0].strip()
        elif normalize_text(t).startswith(normalize_text(v) + " "):
            t = " ".join(t.split()[len(v.split()):]).strip()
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


def _get(prop, key):
    return prop.get(key) if isinstance(prop, dict) \
        else getattr(prop, key, None)


def proposal_identity(prop):
    """(key, record) o (None, motivo_rifiuto)."""
    retailer = str(_get(prop, "retailer") or "").strip().lower()
    vendor = str(_get(prop, "vendor") or "").strip()
    title = str(_get(prop, "title") or "").strip()
    fragrance = _get(prop, "fragrance") or \
        extract_fragrance_name(title, vendor)
    conc = normalize_concentration(_get(prop, "concentration")) or \
        normalize_concentration(title)
    size = _get(prop, "size_ml")
    if retailer == "perfumemarket" and \
            normalize_text(_get(prop, "product_type")) != "perfume":
        return None, "perfumemarket_not_perfume_type"
    if not vendor or not title or not fragrance or not conc or not size:
        return None, "incomplete_identity"
    try:
        size = float(size)
    except (TypeError, ValueError):
        return None, "incomplete_identity"
    if size <= 0 or size > 1000:
        return None, "incomplete_identity"
    title_flags = extract_format_flags(title)
    for field in ("is_tester", "is_refill", "is_gift_set", "is_mini",
                  "is_multi_pack"):
        supplied = _get(prop, field)
        if supplied is not None and supplied is not title_flags[field]:
            return None, "format_metadata_conflict"
    identity = build_identity(
        brand=vendor,
        fragrance_name=str(fragrance),
        title=title,
        concentration=conc,
        size_ml=size,
        is_tester=_get(prop, "is_tester"),
        is_refill=_get(prop, "is_refill"),
        is_gift_set=_get(prop, "is_gift_set"),
        is_mini=_get(prop, "is_mini"),
        is_multi_pack=_get(prop, "is_multi_pack"),
    )
    if not identity.brand or not identity.fragrance \
            or identity.size_ml is None or identity.size_ml != size:
        return None, "incomplete_identity"
    if any(value is None for value in (
        identity.is_tester, identity.is_refill, identity.is_gift_set,
        identity.is_mini, identity.is_multi_pack,
    )):
        return None, "incomplete_identity"
    if any((
        identity.is_tester, identity.is_refill, identity.is_gift_set,
        identity.is_mini, identity.is_multi_pack,
    )):
        return None, "non_standard_sellable_format"
    gtin = str(_get(prop, "gtin") or _get(prop, "sku") or "").strip()
    if retailer != "perfumemarket":
        gtin = str(_get(prop, "gtin") or "").strip()  # SKU Orioudh != GTIN
    if gtin and not gs1_valid(gtin):
        return None, "gtin_invalid"
    key = (
        identity.brand,
        identity.fragrance,
        conc,
        identity.size_ml,
        identity.is_tester,
        identity.is_refill,
        identity.is_gift_set,
        identity.is_mini,
        identity.is_multi_pack,
    )
    return key, {
        "brand": str(vendor).strip(), "fragrance": str(fragrance).strip(),
        "concentration": conc, "size_ml": size, "retailer": retailer,
        "gtin": gtin or None, "url": _get(prop, "url"),
        "title": title,
    }


def expand_catalog(props, catalog_index=None, *, max_batch=200):
    """Proposte -> {additions, review_queue, rejected, counts}.

    catalog_index: set di chiavi identita' gia' in catalogo
    (brand_norm, fragrance_norm, conc, size) o dict chiave->product_id
    per varianti su prodotto esistente.
    """
    catalog_index = catalog_index or {}
    existing = set(catalog_index) if isinstance(catalog_index, dict) \
        else set(catalog_index)
    groups, rejected = defaultdict(list), Counter()
    rejected_examples = defaultdict(list)
    for prop in props or []:
        key, rec = proposal_identity(prop)
        if key is None:
            rejected[rec] += 1
            if len(rejected_examples[rec]) < 3:
                rejected_examples[rec].append({
                    "retailer": str(_get(prop, "retailer") or "").strip().lower(),
                    "title": _get(prop, "title"),
                    "url": _get(prop, "url"),
                })
            continue
        groups[key].append(rec)
    # conflitti GTIN: stesso GTIN su identita' diverse
    gtin_keys = defaultdict(set)
    for key, recs in groups.items():
        for r in recs:
            if r["gtin"]:
                gtin_keys[r["gtin"]].add(key)
    conflict_gtins = {g for g, ks in gtin_keys.items() if len(ks) > 1}

    additions_p, additions_v, review = [], [], []
    identity_outcomes = []

    def record_outcome(key, records, outcome, reason=None):
        identity_outcomes.append({
            "identity_key": list(key),
            "outcome": outcome,
            "reason": reason,
            "retailers": sorted({
                record["retailer"] for record in records
                if record["retailer"]
            }),
            "count": len(records),
            "examples": [record["title"] for record in records[:3]],
        })

    for key in sorted(groups):
        recs = groups[key]
        gtins = {r["gtin"] for r in recs if r["gtin"]}
        retailers = {r["retailer"] for r in recs if r["retailer"]}
        base = recs[0]
        entry = {**base, "count": len(recs),
                 "retailers": sorted(retailers),
                 "gtins": sorted(gtins),
                 "examples": [r["title"] for r in recs[:3]],
                 "source_urls": sorted({r["url"] for r in recs if r["url"]})}
        legacy_regular_key = key[:4] if not any(key[4:]) else None
        if key in existing or (
            legacy_regular_key is not None and legacy_regular_key in existing
        ):
            rejected["already_in_catalog"] += 1
            record_outcome(key, recs, "rejected", "already_in_catalog")
            if len(rejected_examples["already_in_catalog"]) < 3:
                rejected_examples["already_in_catalog"].append({
                    "retailer": base["retailer"],
                    "title": base["title"],
                    "url": base["url"],
                })
            continue
        if gtins & conflict_gtins:
            rejected["gtin_conflict"] += 1
            review.append({**entry, "reason": "gtin_conflict"})
            record_outcome(key, recs, "review_and_rejected", "gtin_conflict")
            continue
        if len(gtins) > 1:
            rejected["identity_multiple_gtins"] += 1
            review.append({**entry, "reason": "identity_multiple_gtins"})
            record_outcome(
                key, recs, "review_and_rejected", "identity_multiple_gtins"
            )
            continue
        tier_a = bool(gtins) or len(retailers) >= 2
        if not tier_a:
            review.append({**entry, "reason": "single_retailer_no_gtin"})
            record_outcome(key, recs, "review", "single_retailer_no_gtin")
            continue
        record_outcome(key, recs, "tier_a")
        gtin = next(iter(gtins), None)
        # Product identity is the fragrance (brand + canonical name),
        # NOT its GTIN, size or concentration. Those identify variants.
        # Hashing the full variant key here split one fragrance into
        # several duplicate products when 50/100 ml or EDP/Extrait
        # appeared in separate retailer proposals.
        product_key = key[:2]
        product_digest = hashlib.sha256(
            "|".join(map(str, product_key)).encode()
        ).hexdigest()[:12]
        variant_digest = hashlib.sha256(
            "|".join(map(str, key[:4])).encode()
        ).hexdigest()[:12]
        product_id = f"SH-ARAB-{product_digest}"
        if isinstance(catalog_index, dict) and (
            catalog_index.get(product_key) or
            catalog_index.get(key) or
            (legacy_regular_key and catalog_index.get(legacy_regular_key))
        ):
            product_id = (
                catalog_index.get(product_key)
                or catalog_index.get(key)
                or catalog_index.get(legacy_regular_key)
            )
        elif product_id not in {p["product_id"] for p in additions_p}:
            additions_p.append({
                "product_id": product_id, "brand_name": base["brand"],
                "canonical_name": base["fragrance"], "aliases": [],
                "concentration": CONC_LONG[base["concentration"]],
            })
        additions_v.append({
            "variant_id": f"VAR-ARAB-{gtin or variant_digest}",
            "product_id": product_id,
            "size_ml": int(base["size_ml"])
            if float(base["size_ml"]).is_integer() else base["size_ml"],
            "concentration": CONC_LONG[base["concentration"]],
            "gtins": [gtin] if gtin else [], "aliases": [],
            "source_urls": entry["source_urls"],
            "evidence_note": (
                f"Tier A: retailers={','.join(sorted(retailers))} "
                f"count={len(recs)} gtin={gtin or 'none'}"),
        })
    cap = max(1, min(int(max_batch or 200), MAX_BATCH))
    truncated = max(0, len(additions_v) - cap)
    additions_v = additions_v[:cap]
    kept = {v["product_id"] for v in additions_v}
    additions_p = [p for p in additions_p if p["product_id"] in kept]
    kept_variant_ids = {variant["variant_id"] for variant in additions_v}
    for outcome in identity_outcomes:
        if outcome["outcome"] != "tier_a":
            continue
        key = tuple(outcome["identity_key"])
        recs = groups[key]
        gtin = next((record["gtin"] for record in recs if record["gtin"]), None)
        variant_digest = hashlib.sha256(
            "|".join(map(str, key[:4])).encode()
        ).hexdigest()[:12]
        expected_variant_id = f"VAR-ARAB-{gtin or variant_digest}"
        if expected_variant_id not in kept_variant_ids:
            outcome["outcome"] = "tier_a_truncated"
            outcome["reason"] = "tier_a_batch_cap"
    return {
        "additions": {
            "schema_version": 1,
            "description": "Controlled Arab catalog expansion Tier A "
                           "(GTIN or 2-retailer corroborated identity).",
            "products": additions_p, "variants": additions_v,
        },
        "review_queue": sorted(
            review, key=lambda e: (-e["count"], e["brand"],
                                   e["fragrance"])),
        "rejected": dict(rejected),
        "rejected_examples": dict(rejected_examples),
        "identity_outcomes": identity_outcomes,
        "counts": {
            "proposals": len(props or []), "identities": len(groups),
            "seed_products": len(additions_p),
            "seed_variants": len(additions_v),
            "review": len(review), "truncated_over_cap": truncated,
        },
    }
