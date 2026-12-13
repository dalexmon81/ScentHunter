#!/usr/bin/env python3
"""CLI dry-run worker Shopify giornaliero: --plan, non chiama retailer."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.workers.shopify_daily import run_shopify_daily

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--retailer", default="orioudh")
    ap.add_argument("--plan", action="store_true")
    a = ap.parse_args()
    if a.plan:
        led = run_shopify_daily(
            retailer=a.retailer, enabled=False, state={},
            fetch_page=lambda p: (0, None), currency_evidence=None,
            robots_checked_at=None, terms_checked_at=None)
        print(json.dumps(led, indent=2))
