"""Fase 1 — tetto reale di copertura coi 3 retailer attivi.

Logica pura, nessun DB, nessun fetch, nessuna promozione.

Problema (12 dic 2026 sera): 54/548 varianti con offerta fresca
(9,9%), uscita Fase 1 >=60% = >=329, mancano 275. Ma il tetto e'
ignoto: una variante conta coperta solo se almeno uno tra Sabina,
Parfumzentrum, Easycosmetic la vende davvero in quel formato.
Inseguire 329 senza sapere il tetto puo' essere impossibile coi
soli 3 retailer — va misurato, non assunto.

Modello a celle variante x retailer, stato per cella:
- fresh_offer / stale_offer: prova che il retailer la vende.
- pending_match: riga retailer in attesa di matching per questa
  variante (prova probabile, non ancora pubblicabile).
- searched_not_found: cercata in rotazione, nessuna riga trovata
  (prova negativa debole: dipende da qualita' query/discovery).
- catalog_gap: retailer vende formato/fragranza non in catalogo
  (non copre questa variante; coda revisione, mai auto-create).
- not_searched: mai cercata su quel retailer (ignoto puro).

Da qui tre numeri onesti, mai un tetto inventato:
- lower_bound: varianti con >=1 prova di vendita (fresh/stale).
- likely_ceiling: lower + varianti solo pending_match.
- upper_bound: totale - varianti not_found su TUTTI i retailer
  attivi (e nessuna prova/pending).
Il tetto vero sta tra lower e upper; likely e' la stima operativa.
Verdetto: feasible_proven / feasible_likely / unknown /
impossible_with_3_retailers. Solo l'ultimo chiude la questione
e impone di dirlo a Piero prima di Fase 3, con numeri.

Piano uscita: giorni stimati solo da throughput e hit-rate
DICHIARATI come ipotesi, mai presentati come misura.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Iterable

ACTIVE_RETAILERS = ("sabina-es", "parfumzentrum-de", "easycosmetic-de")
EXIT_FRACTION = 0.60
PROOF_STATES = {"fresh_offer", "stale_offer"}
KNOWN_STATES = PROOF_STATES | {
    "pending_match", "searched_not_found", "catalog_gap", "not_searched"}


def exit_target(total: int, fraction: float = EXIT_FRACTION) -> int:
    if total <= 0:
        return 0
    return math.ceil(total * fraction)


def classify_variant(states: Iterable[str]) -> str:
    """covered / likely / unknown / proven_absent per una variante."""
    s = set(states)
    if s & PROOF_STATES:
        return "covered"
    if "pending_match" in s:
        return "likely"
    if s and s <= {"searched_not_found", "catalog_gap"}:
        return "proven_absent"
    return "unknown"


def measure_ceiling(cells: Iterable[dict[str, Any]],
                    total_variants: int | None = None,
                    retailers: Iterable[str] = ACTIVE_RETAILERS) -> dict[str, Any]:
    """cells: [{variant_id, retailer, state}]. Celle mancanti =
    not_searched. Retailer fuori allowlist ignorati e contati."""
    retailers = tuple(retailers)
    per_variant: dict[str, dict[str, str]] = defaultdict(dict)
    ignored = 0
    invalid = 0
    for c in cells:
        retailer = str(c.get("retailer") or "")
        state = str(c.get("state") or "")
        variant = str(c.get("variant_id") or "")
        if retailer not in retailers:
            ignored += 1
            continue
        if not variant or state not in KNOWN_STATES:
            invalid += 1
            continue
        prev = per_variant[variant].get(retailer)
        # La prova piu' forte vince: fresh > stale > pending > resto.
        rank = {"fresh_offer": 5, "stale_offer": 4, "pending_match": 3,
                "catalog_gap": 2, "searched_not_found": 1, "not_searched": 0}
        if prev is None or rank[state] > rank[prev]:
            per_variant[variant][retailer] = state

    total = total_variants if total_variants is not None else len(per_variant)
    classes = Counter()
    fresh_covered = 0
    searched_cells = 0
    for variant, by_retailer in per_variant.items():
        states = [by_retailer.get(r, "not_searched") for r in retailers]
        classes[classify_variant(states)] += 1
        if "fresh_offer" in states:
            fresh_covered += 1
        searched_cells += sum(1 for s in states if s != "not_searched")
    # Varianti nel totale ma senza nessuna cella: ignote pure.
    unseen = max(0, total - len(per_variant))
    classes["unknown"] += unseen

    lower = classes["covered"]
    likely = lower + classes["likely"]
    upper = total - classes["proven_absent"]
    target = exit_target(total)
    if upper < target:
        verdict = "impossible_with_3_retailers"
    elif lower >= target:
        verdict = "feasible_proven"
    elif likely >= target:
        verdict = "feasible_likely"
    else:
        verdict = "unknown"
    total_cells = total * len(retailers)
    return {
        "total_variants": total,
        "retailers": list(retailers),
        "fresh_covered": fresh_covered,
        "covered_proof": lower,
        "likely_only": classes["likely"],
        "unknown": classes["unknown"],
        "proven_absent": classes["proven_absent"],
        "lower_bound": lower,
        "likely_ceiling": likely,
        "upper_bound": upper,
        "exit_target": target,
        "gap_to_target": max(0, target - fresh_covered),
        "rotation_searched_pct": round(100 * searched_cells / total_cells, 1)
        if total_cells else 0.0,
        "verdict": verdict,
        "ignored_cells": ignored,
        "invalid_cells": invalid,
    }


def needed_conversion(measure: dict[str, Any]) -> dict[str, Any]:
    """Quanta parte di likely/unknown deve convertirsi per 329."""
    gap = measure["gap_to_target"]
    likely_pool = measure["likely_only"]
    unknown_pool = measure["unknown"]
    from_likely = min(gap, likely_pool)
    rest = gap - from_likely
    return {
        "gap": gap,
        "likely_pool": likely_pool,
        "unknown_pool": unknown_pool,
        "pct_of_likely_needed": round(100 * from_likely / likely_pool, 1)
        if likely_pool else None,
        "pct_of_unknown_needed_after_likely":
            round(100 * rest / unknown_pool, 1) if unknown_pool else None,
        "reachable_even_converting_all_likely_and_unknown":
            gap <= likely_pool + unknown_pool,
    }


def exit_plan(measure: dict[str, Any], targets_per_day: int = 600,
              hit_rates: Iterable[float] = (0.05, 0.10, 0.20),
              fresh_decay_per_day: int = 0) -> dict[str, Any]:
    """Scenari dichiarati: nuove coperte/giorno = target x hit-rate
    meno decadimento freschezza. Nessuno scenario e' una promessa."""
    gap = measure["gap_to_target"]
    scenarios = []
    for rate in hit_rates:
        net = targets_per_day * rate - fresh_decay_per_day
        scenarios.append({
            "hit_rate": rate,
            "net_new_covered_per_day": round(net, 1),
            "days_to_target": math.ceil(gap / net) if net > 0 and gap else
            (0 if gap == 0 else None),
        })
    steps = [
        "1. Completare rotazione: searched_pct -> 100% sui 3 retailer "
        "(finche' e' basso, il tetto resta unknown per costruzione).",
        "2. Rescue pending deduped in priorita' buco->zero: converte "
        "likely in covered senza fetch extra ai retailer.",
        "3. Coda catalogo 64+40 con prova retailer, mai varianti inventate.",
        "4. Refresh in scadenza prima di discovery nuova (freschezza 24h).",
        "5. Se upper_bound < target: dirlo a Piero con numeri, Fase 1 "
        "non chiude coi soli 3 retailer; serve Fase 3 anticipata o "
        "uscita rinegoziata, non gate abbassati.",
    ]
    return {"gap": gap, "targets_per_day_assumed": targets_per_day,
            "scenarios": scenarios, "steps": steps,
            "verdict": measure["verdict"]}


def sensitivity(total: int = 548, fresh_covered: int = 54,
                ceilings: Iterable[int] = (250, 300, 329, 400, 450, 548)
                ) -> list[dict[str, Any]]:
    """Se il tetto vero fosse X, che % del tetto serve catturare?"""
    target = exit_target(total)
    out = []
    for ceiling in ceilings:
        out.append({
            "assumed_ceiling": ceiling,
            "target": target,
            "feasible": ceiling >= target,
            "pct_of_ceiling_to_capture": round(100 * target / ceiling, 1)
            if ceiling else None,
            "new_covered_needed": max(0, target - fresh_covered),
        })
    return out
