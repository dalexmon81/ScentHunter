"""GTIN arricchito solo da pagine che lo espongono esplicitamente.

Mai inventato, mai da SKU retailer, mai da numeri nel titolo.
Candidato != verificato: attach solo dopo match variante + GS1 valido
+ nessun conflitto (canonical_matching resta il gate).
"""
from __future__ import annotations
import json, re
from typing import Any

def gs1_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        return False
    total = 0
    for i, ch in enumerate(reversed(digits[:-1])):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10 == int(digits[-1])

def _candidate(value: Any, source: str) -> dict | None:
    if not isinstance(value, (str, int)):
        return None
    digits = re.sub(r"[\s-]", "", str(value).strip())
    if gs1_valid(digits):
        return {"gtin": digits, "source": source, "status": "candidate_unverified"}
    return None

def extract_gtin_candidates(payload: Any) -> list[dict]:
    """payload: dict raw / JSON-LD / HTML string con label EAN/GTIN esplicita."""
    found: dict[str, dict] = {}
    def add(c):
        if c: found.setdefault(c["gtin"], c)
    def walk(v, path=""):
        if isinstance(v, dict):
            for k, val in v.items():
                if k.lower() in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "ean", "barcode"):
                    add(_candidate(val, f"field:{k}"))
                else:
                    walk(val, path + "/" + k)
        elif isinstance(v, list):
            for item in v: walk(item, path)
        elif isinstance(v, str) and path.endswith("ld+json"):
            try: walk(json.loads(v), path)
            except Exception: pass
    walk(payload)
    if isinstance(payload, str):
        # Solo label esplicita EAN/GTIN/Barcode seguita da cifre; niente titoli.
        for m in re.finditer(r"(?:EAN|GTIN|Barcode)\s*(?:code)?\s*[:\-]?\s*(\d[\d\s-]{6,16}\d)", payload, re.I):
            add(_candidate(m.group(1), "html_label"))
        for m in re.finditer(r'<meta[^>]+(?:property|name)=["\'](?:product:)?(?:gtin|ean)["\'][^>]+content=["\']([^"\']+)', payload, re.I):
            add(_candidate(m.group(1), "meta"))
    return list(found.values())
