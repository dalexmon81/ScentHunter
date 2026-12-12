"""Report giornaliero copertura/freschezza da export JSON (sola lettura).

Uso:
  python -m scripts.daily_monitor_report export.json [--json] [--out report.md]

Exit code: 0 = ok/info, 1 = warning/critical (utile per cron/CI), 2 = uso/input.
L'export in produzione viene dal worker/DB (diagnosi copertura, offerte
attive, ledger automazione, report di ieri in `previous`); qui nessuna
scrittura DB, nessuna chiamata retailer, nessuna promozione.
Schema export: vedi docs/scenthunter-monitor.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.monitor.daily_report import build_daily_report, render_markdown  # noqa: E402


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 2
    try:
        data = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Export non leggibile: {exc}", file=sys.stderr)
        return 2
    report = build_daily_report(data)
    if "--json" in argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    if "--out" in argv:
        idx = argv.index("--out")
        if idx + 1 < len(argv):
            Path(argv[idx + 1]).write_text(render_markdown(report), encoding="utf-8")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
