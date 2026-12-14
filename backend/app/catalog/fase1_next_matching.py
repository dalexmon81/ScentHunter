"""Fase 1 next — rescue matching sicuro per alzare copertura 54/548.

Logica pura, nessun DB, nessuna promozione diretta: restituisce solo
proposte per canonical_matching (gate esistente) o pending classificati.

Perché serve (dati 11-12 dic 2026, vedi docs/scenthunter-fase1-next.md):
pending 1.096 = no_exact 627 + incomplete facts 302 + no declared size 64
+ fragrance not in catalog 40 + concentration mismatch 24 (+ resto).
Le prime due classi sono correggibili in sicurezza SOLO estraendo fatti
espliciti già presenti in titolo/URL/campi e richiedendo candidato unico.

Regole ferme:
- Concentrazione/formato mai indovinati: solo frasi/valori espliciti,
  univoci. Ambiguo (2 taglie, gift set, "2 x 50 ml") = pending.
- "Eau de Parfum Intense" = edp, MAI parfum (Azzaro). "Intense" è
  identità, non si rimuove dal nome.
- Conflitto concentrazione/formato/brand = pending, fail-closed.
  Se un alias esatto appartiene a variante di altra concentrazione,
  niente rescue sulla forma spogliata (regressione PR #1167).
- Catalog gap (formato esplicito senza variante, fragranza assente):
  proposta di coda catalogo, MAI creazione automatica variante.
- Dedupe pending per store+URL/SKU: riprocessare lo stesso pending
  non alza copertura, consuma solo budget fetch.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable
from urllib.parse import urlparse

BRAND_ALIASES = {
    "christian dior": "dior",
    "giorgio armani": "armani",
    "hugo boss": "boss",
    "yves saint laurent": "ysl",
    "jean paul gaultier": "gaultier",
    "paco rabanne": "rabanne",
    "nishane istanbul": "nishane",
}

# Longest/priority-first: eau de parfum prima di parfum intense.
_CONC = [
    ("eau de parfum", "edp"), ("acqua di profumo", "edp"),
    ("agua de perfume", "edp"), ("edp", "edp"),
    ("eau de toilette", "edt"), ("acqua di toilette", "edt"),
    ("edt", "edt"),
    ("extrait de parfum", "extrait"), ("extracto de perfume", "extrait"),
    ("estratto di profumo", "extrait"), ("parfum extrakt", "extrait"),
    ("parfum extract", "extrait"), ("extrait", "extrait"),
    ("eau de cologne", "edc"), ("agua de colonia", "edc"),
    ("acqua di colonia", "edc"), ("edc", "edc"),
    ("eau fraiche", "eau_fraiche"),
    ("parfum intense", "parfum"),
]
# "parfum/perfume" nudo: solo intero, finale, o prima spray/vapo.
_BARE_PARFUM = re.compile(
    r"(?:^|\s)(?:parfum|perfume|profumo)(?:\s+(?:spray|vapo|vaporisateur|natural spray))?\s*$"
    r"|(?:^|\s)(?:parfum|perfume)\s+(?:spray|vapo|vaporisateur)\b")

_GENDER = {"man", "woman", "men", "women", "homme", "femme", "uomo",
           "donna", "herren", "damen", "hombre", "mujer", "for him",
           "for her", "pour homme", "pour femme"}
_DROP = {"spray", "vapo", "vaporisateur", "natural", "eau", "de", "the",
         "for", "pour", "ml", "edp", "edt", "edc", "extrait"}
_SET_MARKERS = ("gift set", "coffret", "geschenkset", "set de regalo",
                "duo", "travel set", "mini set", "discovery set")


def norm(value: Any) -> str:
    s = unicodedata.normalize("NFKD", str(value or "").casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return BRAND_ALIASES.get(s, s)


def extract_concentration(*values: Any) -> str | None:
    """Unica concentrazione esplicita tra i valori, altrimenti None.

    Due concentrazioni diverse esplicite = conflitto = None (pending),
    mai scegliere la prima.
    """
    found: set[str] = set()
    for value in values:
        text = f" {norm(value)} "
        if not text.strip():
            continue
        matched_spans = []
        for phrase, code in _CONC:
            if f" {phrase} " in text:
                # evita che "parfum intense" dentro "eau de parfum intense"
                # conti come seconda concentrazione
                if phrase == "parfum intense" and " eau de parfum " in text:
                    continue
                if phrase == "extrait" and "extrait de parfum" in text:
                    continue
                found.add(code)
                matched_spans.append(phrase)
        if not matched_spans and _BARE_PARFUM.search(norm(value)):
            found.add("parfum")
    return found.pop() if len(found) == 1 else None


def extract_size_ml(*values: Any) -> int | None:
    """Formato esplicito univoco da titolo/slug/campo, altrimenti None.

    Accetta 100 ml / 100ml / 3.4 fl oz solo se unico; gift set, duo,
    "2 x 50", due taglie diverse = None. Range plausibile 5-500 ml.
    """
    sizes: set[int] = set()
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if 5 <= float(value) <= 500 and float(value) == int(value):
                sizes.add(int(value))
            continue
        text = norm(value)
        raw = str(value).lower().replace(",", ".")
        if any(m in text for m in _SET_MARKERS):
            return None
        if re.search(r"\b\d+\s*x\s*\d+\s*ml\b", text):
            return None
        for m in re.finditer(r"\b(\d{1,3})\s*ml\b", text):
            sizes.add(int(m.group(1)))
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(?:fl\s*)?oz\b", raw):
            oz = float(m.group(1))
            ml = round(oz * 29.5735)
            # solo conversioni standard quasi esatte (1.7->50, 3.4->100)
            for std in (30, 50, 75, 100, 125, 150, 200):
                if abs(ml - std) <= 2:
                    sizes.add(std)
    sizes = {s for s in sizes if 5 <= s <= 500}
    return sizes.pop() if len(sizes) == 1 else None


def _name_tokens(name: Any, brand: Any = None) -> set[str]:
    text = norm(name)
    # rimuovi prefisso brand dal titolo ("Christian Dior Sauvage")
    for alias, canon in sorted(BRAND_ALIASES.items(), key=lambda kv: -len(kv[0])):
        if text.startswith(alias + " "):
            text = text[len(alias) + 1:]
            break
    b = norm(brand)
    if b and text.startswith(b + " "):
        text = text[len(b) + 1:]
    # frasi concentrazione fuori dal nome; "intense" resta
    for phrase, _ in _CONC:
        text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text)
    toks = set()
    for t in text.split():
        if t in _DROP or t in _GENDER or t.isdigit():
            continue
        if t in ("parfum", "perfume", "profumo", "toilette", "cologne",
                 "colonia", "fraiche"):
            continue
        toks.add(t)
    return toks


def _exact_forms(variant: dict) -> set[str]:
    forms = {norm(variant.get("name"))}
    for a in variant.get("aliases") or []:
        forms.add(norm(a))
    return {f for f in forms if f}


def propose_match(retailer: dict, variants: Iterable[dict]) -> dict:
    """retailer: brand,name/title,concentration,size_ml,url
    variants: id,brand,name,aliases,concentration,size_ml
    Ritorna propose|pending|catalog_gap con motivo macchina.
    """
    variants = list(variants)
    title = retailer.get("name") or retailer.get("title") or ""
    url_path = urlparse(str(retailer.get("url") or "")).path
    conc = extract_concentration(retailer.get("concentration"), title)
    size = extract_size_ml(retailer.get("size_ml"), title, url_path)
    if conc is None:
        return _pending("incomplete_identity:concentration")
    if size is None:
        return _pending("incomplete_identity:size")
    rb = norm(retailer.get("brand"))
    rt = _name_tokens(title, retailer.get("brand"))
    if not rt:
        return _pending("incomplete_identity:name")

    # Guard PR #1167: alias/nome esatto di altra concentrazione blocca.
    bare = norm(title)
    for v in variants:
        if rb and norm(v.get("brand")) and rb != norm(v.get("brand")):
            continue
        vc = extract_concentration(v.get("concentration")) or norm(v.get("concentration")) or None
        if vc and vc != conc and bare in _exact_forms(v):
            return _pending("canonical_concentration_conflict")

    hits, same_name_wrong_size = [], False
    for v in variants:
        if rb and norm(v.get("brand")) and rb != norm(v.get("brand")):
            continue
        vc = extract_concentration(v.get("concentration")) or norm(v.get("concentration")) or None
        if vc != conc:
            continue
        vt = _name_tokens(v.get("name"), v.get("brand"))
        if not vt or not (rt <= vt or vt <= rt):
            continue
        if v.get("size_ml") is not None and int(v["size_ml"]) != size:
            same_name_wrong_size = True
            continue
        if v.get("size_ml") is None:
            continue  # variante senza formato dichiarato: mai agganciare
        hits.append(v)
    if len(hits) == 1:
        return {"status": "propose", "variant_id": hits[0].get("id"),
                "reason": "unique_explicit_identity",
                "concentration": conc, "size_ml": size}
    if len(hits) > 1:
        return _pending("ambiguous_candidates", candidates=len(hits))
    if same_name_wrong_size:
        return {"status": "catalog_gap", "variant_id": None,
                "reason": "explicit_size_has_no_canonical_variant",
                "concentration": conc, "size_ml": size,
                "action": "queue_catalog_review_never_auto_create"}
    return {"status": "catalog_gap", "variant_id": None,
            "reason": "retailer_fragrance_not_in_catalog",
            "concentration": conc, "size_ml": size,
            "action": "queue_catalog_review_never_auto_create"}


def _pending(reason: str, **extra: Any) -> dict:
    return {"status": "pending", "variant_id": None, "reason": reason, **extra}


def pending_key(row: dict) -> str:
    """Chiave dedupe stabile: store + SKU/URL normalizzato."""
    ident = str(row.get("sku") or row.get("external_product_id") or "").strip()
    if not ident:
        u = urlparse(str(row.get("url") or ""))
        ident = (u.netloc + u.path).lower().rstrip("/")
    raw = f"{norm(row.get('store'))}|{ident.lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def triage_pending(rows: Iterable[dict]) -> dict:
    """Dedupe + conteggi per motivo/store + priorità copertura.

    Priorità: pending su variante a zero / cella buco valgono copertura
    nuova; pending su variante già coperta valgono solo confronto.
    rows possono portare variant_covered: bool, hole_cell: bool.
    """
    seen: dict[str, dict] = {}
    dupes = 0
    for r in rows:
        k = pending_key(r)
        if k in seen:
            dupes += 1
            continue
        seen[k] = r
    uniq = list(seen.values())
    by_reason = Counter(r.get("reason") or "unknown" for r in uniq)
    by_store = Counter(r.get("store") or "?" for r in uniq)
    scored = []
    for r in uniq:
        score = 0
        if r.get("hole_cell"):
            score += 3
        if r.get("variant_covered") is False:
            score += 2
        if (r.get("reason") or "").startswith(("no_exact", "incomplete")):
            score += 1  # correggibile con fatti espliciti
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    return {
        "total_in": len(uniq) + dupes, "unique": len(uniq),
        "duplicates_skipped": dupes,
        "by_reason": dict(by_reason.most_common()),
        "by_store": dict(by_store.most_common()),
        "priority_keys": [pending_key(r) for _, r in scored[:50]],
        "summary_line": "PENDING unique=%d dupes=%d %s" % (
            len(uniq), dupes,
            " ".join(f"{k}={v}" for k, v in by_reason.most_common())),
    }


def coverage_math(covered: int = 54, total: int = 548,
                  target_pct: float = 60.0) -> dict:
    need = int(-(-total * target_pct // 100))  # ceil
    return {"covered": covered, "total": total,
            "pct": round(100 * covered / total, 1) if total else 0.0,
            "target_variants": need, "gap": max(0, need - covered)}
