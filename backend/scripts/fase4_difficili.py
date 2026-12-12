"""CLI dry-run Fase 4: piano prova o valutazione evidenza JSON.

Non chiama retailer, non attiva nulla. Uso:
  python fase4_difficili.py --plan notino-de|bplatz|deloox-de
  python fase4_difficili.py --evaluate evidenza.json
Evidenza: {"store_slug": ..., "offers": [...]}. Exit 1 se prova FAIL.
"""
from __future__ import annotations
import argparse, json, sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.fase4_difficili import ProofPlan, SPECS, evaluate_proof

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", choices=sorted(SPECS))
    ap.add_argument("--evaluate")
    args = ap.parse_args()
    if args.plan:
        plan = ProofPlan().clamped()
        print(json.dumps({"store_slug": args.plan,
                          "allowed_routes": sorted(SPECS[args.plan].allowed_routes),
                          "plan": asdict(plan)}, indent=2))
        return 0
    if args.evaluate:
        data = json.loads(Path(args.evaluate).read_text())
        result = evaluate_proof(data["store_slug"], data.get("offers", []),
                                now=datetime.now(timezone.utc))
        print(json.dumps(asdict(result), indent=2))
        return 0 if result.passed else 1
    ap.error("serve --plan o --evaluate")

if __name__ == "__main__":
    raise SystemExit(main())
