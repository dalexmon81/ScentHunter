#!/usr/bin/env python3
"""CLI dry-run: --plan mostra il piano, --evaluate valuta un JSON salvato.
Non chiama mai i retailer."""
import argparse, json, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.connectors.shopify_products import plan_fetch, parse_products

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--retailer", required=True)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--evaluate")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--currency-explicit", action="store_true")
    a = ap.parse_args()
    if a.plan:
        p = plan_fetch(a.retailer, enabled=False, robots_checked_at=None,
                       terms_checked_at=None)
        print(json.dumps({"retailer": p.retailer, "urls": p.urls,
                          "blocked_reason": p.blocked_reason}, indent=2))
    elif a.evaluate:
        payload = json.loads(Path(a.evaluate).read_text())
        r = parse_products(payload, a.retailer,
                           captured_at=datetime.now(timezone.utc),
                           currency=a.currency,
                           currency_explicit=a.currency_explicit)
        print(json.dumps({"proposals": len(r.proposals),
                          "rejected": r.rejected}, indent=2, default=str))
