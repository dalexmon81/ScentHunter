"""CLI dry-run espansione catalogo arabo: JSON in, JSON out.

Input: lista proposte {retailer, vendor, title, concentration,
size_ml, gtin/sku, product_type, url}. Output additions
supplementali + coda revisione. Nessuna scrittura DB, nessun fetch.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from backend.app.catalog.catalog_arab import expand_catalog
except ModuleNotFoundError:  # layout produzione app.*
    from app.catalog.catalog_arab import expand_catalog  # type: ignore


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--proposals", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-batch", type=int, default=200)
    args = ap.parse_args()
    props = json.loads(Path(args.proposals).read_text())
    result = expand_catalog(props, max_batch=args.max_batch)
    Path(args.out).write_text(json.dumps(result, indent=2,
                                          ensure_ascii=False))
    print(json.dumps(result["counts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
