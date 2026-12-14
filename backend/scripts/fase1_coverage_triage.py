"""CLI triage pending Fase 1: export JSON -> report, sola lettura.

Uso: python fase1_coverage_triage.py export.json
export: {"covered":54,"total":548,"pending":[{store,reason,url,sku,
variant_covered,hole_cell}]}
Nessuna promozione, nessun fetch: decide solo ordine di lavoro.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.catalog.fase1_next_matching import coverage_math, triage_pending


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("uso: fase1_coverage_triage.py export.json", file=sys.stderr)
        return 2
    data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    cov = coverage_math(int(data.get("covered", 54)), int(data.get("total", 548)))
    tri = triage_pending(data.get("pending") or [])
    print(f"Copertura {cov['covered']}/{cov['total']} = {cov['pct']}% "
          f"(target 60% = {cov['target_variants']}, mancano {cov['gap']})")
    print(tri["summary_line"])
    print("Per store:", tri["by_store"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
