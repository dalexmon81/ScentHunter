"""CLI dry-run: piano prova o valutazione evidenza JSON. Nessuna rete."""
import argparse, json, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.fase3_altri_live_proof import ProofPlan, SPECS, evaluate_proof

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", choices=sorted(SPECS), required=True)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--evidence", help="JSON list of offers captured by legacy path")
    args = ap.parse_args()
    plan = ProofPlan().clamped()
    if args.plan or not args.evidence:
        print(json.dumps({"store": args.store, "enabled": False,
                          "queries": list(plan.queries),
                          "max_product_pages": plan.max_product_pages,
                          "delay_seconds": plan.delay_seconds,
                          "blocked_cooldown_hours": plan.blocked_cooldown_hours,
                          "min_offers": plan.min_offers}, indent=2))
        return 0
    offers = json.loads(Path(args.evidence).read_text())
    res = evaluate_proof(args.store, offers, now=datetime.now(timezone.utc), plan=plan)
    print(json.dumps({"store": res.store_slug, "passed": res.passed,
                      "valid_offers": res.valid_offers,
                      "required_present": res.required_present,
                      "blockers": res.blockers, "rejections": res.rejections}, indent=2))
    return 0 if res.passed else 1

if __name__ == "__main__":
    raise SystemExit(main())
