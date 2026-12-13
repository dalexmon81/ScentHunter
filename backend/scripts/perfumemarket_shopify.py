"""CLI dry-run Perfumemarket Shopify: --plan (default, bloccato
disabled) o --evaluate file.json con evidenza datata. Nessuna
chiamata al retailer da questo script."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.connectors.perfumemarket_shopify import (
    StoreEvidence, parse_products)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--evaluate")
    args = ap.parse_args()
    if not args.evaluate:
        print(json.dumps({"enabled": False, "retailer": "perfumemarket",
                          "filter": "product_type=Perfume",
                          "gtin_first": True, "status": "disabled"}))
        return 0
    now = datetime.now(timezone.utc)
    ev = StoreEvidence(
        "EUR", "https://perfumemarket.eu/products/x", True, True,
        "https://perfumemarket.eu/products/x", now)
    payload = json.loads(Path(args.evaluate).read_text())
    r = parse_products(payload, captured_at=now, evidence=ev, now=now)
    print(json.dumps({"proposals": len(r.proposals),
                      "with_gtin": sum(1 for p in r.proposals if p.gtin),
                      "rejected": r.reason_counts()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
