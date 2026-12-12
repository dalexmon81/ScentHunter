"""Diagnosi pending raggruppati: motivi, esempi, classificazione.

Uso in automazione Fase0: alimenta ledger/diagnosi giornaliera.
Classi: fixable_matching | catalog_gap | not_sellable_or_unknown.
Mai promuovere da qui: solo diagnosi.
"""
from __future__ import annotations
from collections import Counter, defaultdict

CLASS = {
    "no_exact_canonical_name_and_brand_match": "fixable_matching",
    "incomplete_variant_identity": "fixable_matching",
    "canonical_concentration_conflict": "fixable_matching",
    "retailer_identity_metadata_conflict:concentration": "fixable_matching",
    "canonical_product_has_no_declared_variants": "catalog_gap",
    "explicit_size_has_no_canonical_variant": "catalog_gap",
    "retailer_fragrance_not_in_catalog": "catalog_gap",
    "no_candidates": "not_sellable_or_unknown",
}

def diagnose(rows: list[dict], examples_per_reason: int = 3) -> dict:
    """rows: {reason, store, title, url} dai pending/ledger."""
    counts = Counter(r.get("reason") or "unknown" for r in rows)
    examples: dict[str, list] = defaultdict(list)
    by_store: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        reason = r.get("reason") or "unknown"
        by_store[r.get("store") or "?"][reason] += 1
        if len(examples[reason]) < examples_per_reason:
            examples[reason].append({"store": r.get("store"), "title": r.get("title"), "url": r.get("url")})
    groups = [{
        "reason": reason, "count": count,
        "class": CLASS.get(reason, "not_sellable_or_unknown"),
        "examples": examples[reason],
    } for reason, count in counts.most_common()]
    return {"total_pending": len(rows), "groups": groups,
            "by_store": {s: dict(c) for s, c in by_store.items()},
            "summary_line": "PENDING " + " ".join(f"{g['reason']}={g['count']}" for g in groups)}
