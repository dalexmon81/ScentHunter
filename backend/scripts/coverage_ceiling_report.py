"""CLI: export JSON celle variante x retailer -> report tetto Fase 1.

Input: {"total_variants": 548, "cells": [{"variant_id": "...",
"retailer": "sabina-es", "state": "fresh_offer"}, ...]}
Stati: fresh_offer, stale_offer, pending_match, searched_not_found,
catalog_gap, not_searched. Solo lettura, nessun fetch, nessun DB.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.catalog.coverage_ceiling import (  # noqa: E402
    exit_plan, measure_ceiling, needed_conversion, sensitivity)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", help="file JSON export celle")
    parser.add_argument("--targets-per-day", type=int, default=600)
    args = parser.parse_args(argv)
    data = json.loads(Path(args.export).read_text(encoding="utf-8"))
    measure = measure_ceiling(data.get("cells", []),
                              total_variants=data.get("total_variants"))
    report = {"measure": measure,
              "needed_conversion": needed_conversion(measure),
              "exit_plan": exit_plan(measure, args.targets_per_day),
              "sensitivity": sensitivity(measure["total_variants"],
                                         measure["fresh_covered"])}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if measure["verdict"] == "impossible_with_3_retailers" else 0


if __name__ == "__main__":
    raise SystemExit(main())
