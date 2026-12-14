"""Precisione ricerca ScentHunter: niente substring che allarga i risultati.

Problema osservato (2026-12-12): "Hugo Boss" restituiva 30 prodotti/116
offerte con risultati non pertinenti. Causa nel catalogo attuale: ogni token
e' cercato con ``contains`` (substring) su brand OR nome OR concentrazione,
quindi "boss" combacia dentro altre parole e i token possono combaciare in
campi/prodotti diversi senza che il brand sia davvero Hugo Boss.

Regole qui (logica pura, nessuna query retailer, nessun DB):
- token interi normalizzati (accenti/punteggiatura), mai substring interna:
  "boss" != "bossy", "dior" != "diorama". Prefisso solo per autocomplete
  esplicito (``allow_prefix=True``, token >= 3) e a inizio parola.
- brand riconosciuto nella query (frase piu' lunga, alias inclusi) = filtro
  duro sul brand canonico; i token restanti devono stare nel nome.
- query multi-token senza brand: TUTTI i token significativi devono stare
  nello stesso candidato (brand+nome); niente risultati parziali.
- concentrazione (edp/edt/parfum/toilette/...) e formato (100, 100ml) sono
  selettori duri, non token nome; "intense" resta identita', mai rimosso.
- parole descrittive (spray, vaporisateur, eau de...) ignorate solo se resta
  almeno un token significativo.
- ranking: brand+nome esatto > brand+tutti i token nome > tutti i token >
  prefisso; a parita' nome piu' corto (piu' specifico) prima. Le commissioni
  non entrano mai nel ranking.
- typo: nessun fuzzy silenzioso. ``suggest`` propone solo correzioni a
  distanza 1 per token >=5 quando non c'e' nessun risultato esatto.
"""
from __future__ import annotations

import re
import unicodedata

# Alias -> brand canonico (chiavi gia' normalizzate). Solo alias attestati
# nel lavoro ScentHunter; aggiungere solo con prova di catalogo.
BRAND_ALIASES = {
    "hugo boss": "hugo boss",
    "boss": "hugo boss",
    "hugo": "hugo boss",
    "christian dior": "dior",
    "dior": "dior",
    "giorgio armani": "armani",
    "armani": "armani",
    "yves saint laurent": "ysl",
    "saint laurent": "ysl",
    "ysl": "ysl",
    "jean paul gaultier": "jean paul gaultier",
    "gaultier": "jean paul gaultier",
    "paco rabanne": "rabanne",
    "rabanne": "rabanne",
    "french avenue": "french avenue",
    "rasasi": "rasasi",
    "azzaro": "azzaro",
    "lattafa": "lattafa",
}

DESCRIPTORS = {
    "spray", "vap", "vapo", "vaporisateur", "natural", "profumo", "perfume",
    "parfumspray", "ml",
}
CONCENTRATIONS = {
    "edp": "eau de parfum",
    "edt": "eau de toilette",
    "edc": "eau de cologne",
    "parfum": "parfum",
    "toilette": "eau de toilette",
    "cologne": "eau de cologne",
    "extrait": "extrait de parfum",
}
# Frasi concentrazione da riconoscere prima dei token singoli.
_CONC_PHRASES = (
    (("eau", "de", "parfum", "intense"), "eau de parfum intense"),
    (("eau", "de", "parfum"), "eau de parfum"),
    (("eau", "de", "toilette", "intense"), "eau de toilette intense"),
    (("eau", "de", "toilette"), "eau de toilette"),
    (("eau", "de", "cologne"), "eau de cologne"),
    (("extrait", "de", "parfum"), "extrait de parfum"),
    (("parfum", "intense"), "parfum intense"),
)


def normalize(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode().casefold()
    text = text.replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def tokens(value) -> list[str]:
    return normalize(value).split()


def canonical_brand(value) -> str:
    norm = normalize(value)
    return BRAND_ALIASES.get(norm, norm)


def _extract_concentration(toks: list[str]) -> tuple[str | None, list[str]]:
    for phrase, label in _CONC_PHRASES:
        n = len(phrase)
        for i in range(len(toks) - n + 1):
            if tuple(toks[i:i + n]) == phrase:
                return label, toks[:i] + toks[i + n:]
    for i, tok in enumerate(toks):
        if tok in CONCENTRATIONS:
            return CONCENTRATIONS[tok], toks[:i] + toks[i + 1:]
    return None, toks


def _extract_size(toks: list[str]) -> tuple[int | None, list[str]]:
    out, size = [], None
    for tok in toks:
        m = re.fullmatch(r"(\d{1,4})ml", tok)
        if m:
            size = int(m.group(1))
        elif tok.isdigit() and 5 <= int(tok) <= 1000:
            size = int(tok)
        else:
            out.append(tok)
    return size, out


def _detect_brand(toks: list[str], known_brands=()) -> tuple[str | None, list[str]]:
    """Frase brand piu' lunga presente come sequenza contigua di token."""
    aliases = dict(BRAND_ALIASES)
    for brand in known_brands or ():
        norm = normalize(brand)
        if norm:
            aliases.setdefault(norm, canonical_brand(brand))
    best = None  # (lunghezza, posizione, canonico)
    for alias, canon in aliases.items():
        parts = alias.split()
        n = len(parts)
        for i in range(len(toks) - n + 1):
            if toks[i:i + n] == parts and (best is None or n > best[0]):
                best = (n, i, canon)
    if best is None:
        return None, toks
    n, i, canon = best
    return canon, toks[:i] + toks[i + n:]


def parse_query(query, known_brands=()) -> dict:
    toks = tokens(query)
    concentration, toks = _extract_concentration(toks)
    size_ml, toks = _extract_size(toks)
    brand, rest = _detect_brand(toks, known_brands)
    name_tokens = [t for t in rest if t not in DESCRIPTORS]
    if not name_tokens and brand is None:
        # Query di soli descrittori ("spray"): nessun significato, zero hit.
        name_tokens = []
    return {
        "brand": brand,
        "name_tokens": name_tokens,
        "concentration": concentration,
        "size_ml": size_ml,
        "empty": brand is None and not name_tokens
                 and concentration is None and size_ml is None,
    }


def _candidate_fields(candidate: dict) -> dict:
    brand = canonical_brand(candidate.get("brand"))
    name_toks = tokens(candidate.get("name"))
    # Il nome catalogo puo' contenere brand/concentrazione: toglili dal nome
    # cosi' il confronto nome resta sull'identita' della fragranza.
    conc, name_toks = _extract_concentration(name_toks)
    if not conc:
        conc = normalize(candidate.get("concentration")) or None
        conc = {"edp": "eau de parfum", "edt": "eau de toilette"}.get(conc, conc)
    brand_toks = tokens(candidate.get("brand"))
    if name_toks[:len(brand_toks)] == brand_toks and brand_toks:
        name_toks = name_toks[len(brand_toks):]
    sizes = set()
    if candidate.get("size_ml"):
        sizes.add(int(candidate["size_ml"]))
    for fmt in candidate.get("formats") or ():
        if isinstance(fmt, dict) and fmt.get("size_ml"):
            sizes.add(int(fmt["size_ml"]))
    return {"brand": brand, "name_tokens": name_toks,
            "concentration": conc, "sizes": sizes}


def _token_hit(token: str, pool: list[str], allow_prefix: bool) -> str | None:
    if token in pool:
        return "exact"
    if allow_prefix and len(token) >= 3 and any(p.startswith(token) for p in pool):
        return "prefix"
    return None


def score_candidate(parsed: dict, candidate: dict, *, allow_prefix=False):
    """None = escluso. Altrimenti (score, motivi) con score piu' alto meglio."""
    if parsed["empty"]:
        return None
    fields = _candidate_fields(candidate)
    reasons = []
    if parsed["brand"] is not None:
        if fields["brand"] != parsed["brand"]:
            return None
        reasons.append("brand_exact")
    if parsed["concentration"] is not None:
        if fields["concentration"] != parsed["concentration"]:
            return None
        reasons.append("concentration_exact")
    if parsed["size_ml"] is not None:
        if parsed["size_ml"] not in fields["sizes"]:
            return None
        reasons.append("size_exact")

    wanted = parsed["name_tokens"]
    if parsed["brand"] is not None:
        pool = fields["name_tokens"]
    else:
        pool = tokens(candidate.get("brand")) + fields["name_tokens"]
    hits = []
    for token in wanted:
        hit = _token_hit(token, pool, allow_prefix)
        if hit is None:
            return None  # multi-token: tutti o niente, niente parziali
        hits.append(hit)

    if not wanted:
        score = 50  # solo brand/selettori: tutto il brand, ordinato per nome
    elif hits == ["exact"] * len(hits) and wanted == fields["name_tokens"]:
        score = 100
        reasons.append("name_exact")
    elif all(h == "exact" for h in hits):
        score = 90
        reasons.append("name_tokens_all")
    else:
        score = 60
        reasons.append("name_prefix")
    if parsed["brand"] is not None:
        score += 10
    # Specificita': a parita' di score, nome piu' corto = piu' pertinente.
    specificity = -len(fields["name_tokens"])
    return (score, specificity), reasons


def rank_results(query, candidates, *, known_brands=(), allow_prefix=False,
                 limit=None) -> list[dict]:
    """Filtra e ordina candidati {brand,name,concentration,size_ml/formats}.

    Restituisce copie con ``_search_score`` e ``_search_reasons`` per debug;
    l'ordinamento offerte dentro la scheda (totale reale) non cambia.
    """
    parsed = parse_query(query, known_brands)
    scored = []
    for candidate in candidates or ():
        result = score_candidate(parsed, candidate, allow_prefix=allow_prefix)
        if result is None:
            continue
        key, reasons = result
        item = dict(candidate)
        item["_search_score"] = key[0]
        item["_search_reasons"] = reasons
        scored.append((key, normalize(candidate.get("brand")),
                       normalize(candidate.get("name")), item))
    scored.sort(key=lambda row: (-row[0][0], -row[0][1], row[1], row[2]))
    out = [row[3] for row in scored]
    return out[:limit] if limit else out


def _edit_distance_le1(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return True
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    i = j = diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diff += 1
            j += 1
            if diff > 1:
                return False
    return True


def suggest(query, vocabulary, *, limit=5) -> list[str]:
    """Solo per zero risultati esatti: 'forse cercavi', mai auto-sostituzione."""
    out = []
    for token in tokens(query):
        if len(token) < 5:
            continue
        for word in vocabulary or ():
            word = normalize(word)
            if word and word != token and _edit_distance_le1(token, word):
                out.append(word)
    return sorted(set(out))[:limit]
