"""Monitoraggio giornaliero copertura/freschezza ScentHunter (logica pura).

Scopo: i buchi devono uscire da soli ogni giorno, non dai controlli
manuali di Piero. Questo modulo NON legge DB, NON chiama retailer, NON
promuove offerte e NON abbassa gate: riceve un export/snapshot gia'
raccolto dal worker (diagnosi copertura + offerte attive + ledger
automazione) e produce metriche, delta vs ieri, alert e report markdown.

Regole di fiducia (invariate):
- offerta fresca solo se captured_at < 24h; fonte API.SH solo se
  provider_fetched_at < 12h (mai source_updated_at per API.SH);
- dato mancante = "unknown"/alert data_missing, mai stimato o inventato;
- out-of-stock fresco resta pubblicabile: la disponibilita' e' riportata,
  non usata per nascondere l'offerta dal conteggio freschezza;
- commissioni/affiliazione mai nelle metriche di ordinamento o alert.

Integrazione prevista: il worker Fase 0, una volta al giorno, passa qui
diagnosis_summary() + offerte attive + stato automazione, salva il report
nel ledger (chiave = data, idempotente) e logga summary_line. Lo script
backend/scripts/daily_monitor_report.py fa la stessa cosa da export JSON.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

FRESH_HOURS = 24.0
API_SH_FRESH_HOURS = 12.0
EXPIRING_HOURS = 20.0  # finestra "in scadenza" prima delle 24h

DEFAULT_THRESHOLDS = {
    "min_fresh_pct": 95.0,          # uscita Fase 0: >=95% offerte fresche
    "min_coverage_pct": 60.0,       # uscita Fase 1: >=60% varianti coperte
    "max_automation_silence_min": 60.0,  # ciclo ogni 15 min: 60 = 4 cicli persi
    "coverage_drop_alert": 1,       # varianti coperte perse vs ieri
}
# Clamp: una config sbagliata non puo' spegnere gli alert ne' renderli assurdi.
THRESHOLD_LIMITS = {
    "min_fresh_pct": (50.0, 100.0),
    "min_coverage_pct": (0.0, 100.0),
    "max_automation_silence_min": (15.0, 1440.0),
    "coverage_drop_alert": (1, 100),
}


def thresholds_config(raw: dict | None = None) -> dict:
    raw = raw or {}
    config = {}
    for key, default in DEFAULT_THRESHOLDS.items():
        try:
            value = type(default)(raw.get(key, default))
        except (TypeError, ValueError):
            value = default
        low, high = THRESHOLD_LIMITS[key]
        config[key] = min(high, max(low, value))
    return config


def parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def offer_age_hours(offer: dict, now: datetime) -> float | None:
    """Eta' rilevante per il gate: provider_fetched_at per API.SH, altrimenti
    captured_at. None se il timestamp del gate manca/non e' leggibile."""
    source = str(offer.get("source") or "").lower()
    if "api.sh" in source or "api_sh" in source:
        stamp = parse_dt(offer.get("provider_fetched_at"))
    else:
        stamp = parse_dt(offer.get("captured_at"))
    if stamp is None:
        return None
    return (now - stamp).total_seconds() / 3600.0


def offer_freshness(offer: dict, now: datetime) -> str:
    """fresh | expiring | stale | unknown, secondo il gate vero."""
    source = str(offer.get("source") or "").lower()
    limit = API_SH_FRESH_HOURS if ("api.sh" in source or "api_sh" in source) else FRESH_HOURS
    age = offer_age_hours(offer, now)
    if age is None or age < 0:
        return "unknown"
    if age >= limit:
        return "stale"
    # "in scadenza" = ultimo sesto della finestra (20-24h, 10-12h API.SH)
    if age >= limit * (EXPIRING_HOURS / FRESH_HOURS):
        return "expiring"
    return "fresh"


def coverage_metrics(data: dict) -> dict:
    """Da righe varianti (publishable_by_store) o da summary gia' calcolata
    (output di automation.diagnosis_summary). Nessun totale inventato:
    se mancano entrambi, i conteggi sono None."""
    rows = data.get("variants")
    if isinstance(rows, list) and rows:
        per_store: Counter = Counter()
        with_pub = 0
        holes = 0
        for row in rows:
            by_store = row.get("publishable_by_store") or {}
            total = sum(int(v or 0) for v in by_store.values())
            if total > 0:
                with_pub += 1
                holes += sum(1 for v in by_store.values() if not v)
            for store, count in by_store.items():
                per_store[store] += int(count or 0)
        total_variants = len(rows)
        return {
            "variants": total_variants,
            "with_publishable": with_pub,
            "at_zero": total_variants - with_pub,
            "hole_cells": holes,
            "coverage_pct": round(100.0 * with_pub / total_variants, 1),
            "publishable_by_store": dict(sorted(per_store.items())),
            "source": "variant_rows",
        }
    summary = data.get("coverage") or {}
    if summary.get("variants"):
        variants = int(summary["variants"])
        with_pub = int(summary.get("with_publishable") or 0)
        return {
            "variants": variants,
            "with_publishable": with_pub,
            "at_zero": int(summary.get("at_zero", variants - with_pub)),
            "hole_cells": summary.get("hole_cells"),
            "coverage_pct": round(100.0 * with_pub / variants, 1),
            "publishable_by_store": summary.get("publishable_by_store") or {},
            "source": "coverage_summary",
        }
    return {"variants": None, "with_publishable": None, "at_zero": None,
            "hole_cells": None, "coverage_pct": None,
            "publishable_by_store": {}, "source": "missing"}


def freshness_metrics(offers: list[dict], now: datetime) -> dict:
    active = [o for o in offers if o.get("active", True)]
    buckets = Counter(offer_freshness(o, now) for o in active)
    per_store: dict[str, Counter] = {}
    expiring, stale = [], []
    for offer in active:
        state = offer_freshness(offer, now)
        store = offer.get("store") or "?"
        per_store.setdefault(store, Counter())[state] += 1
        per_store[store]["active"] += 1
        if offer.get("publishable") is True:
            per_store[store]["publishable"] += 1
        entry = {"store": store, "title": offer.get("title"),
                 "variant_id": offer.get("variant_id"),
                 "age_hours": (round(offer_age_hours(offer, now), 1)
                               if offer_age_hours(offer, now) is not None else None),
                 "availability": offer.get("availability")}
        if state == "expiring":
            expiring.append(entry)
        elif state == "stale":
            stale.append(entry)
    known = buckets["fresh"] + buckets["expiring"] + buckets["stale"]
    fresh_like = buckets["fresh"] + buckets["expiring"]
    return {
        "active_offers": len(active),
        "fresh": buckets["fresh"], "expiring": buckets["expiring"],
        "stale": buckets["stale"], "unknown_age": buckets["unknown"],
        # % fresca solo sulle eta' note; unknown resta visibile a parte.
        "fresh_pct": round(100.0 * fresh_like / known, 1) if known else None,
        "publishable_explicit": sum(1 for o in active if o.get("publishable") is True),
        "per_store": {s: dict(c) for s, c in sorted(per_store.items())},
        "expiring_offers": sorted(expiring, key=lambda e: -(e["age_hours"] or 0))[:20],
        "stale_offers": sorted(stale, key=lambda e: -(e["age_hours"] or 0))[:20],
    }


def watchlist_status(data: dict, offers: list[dict], now: datetime) -> list[dict]:
    """Prodotti test (Hawas Kobra, Liquid Brun): presenti e freschi o no.
    Match per sottostringa normalizzata nel titolo variante/offerta."""
    names = data.get("watchlist") or ["Hawas Kobra", "Liquid Brun"]
    result = []
    for name in names:
        needle = str(name).lower()
        hits = [o for o in offers if o.get("active", True) and needle in
                str(o.get("title") or o.get("variant_name") or "").lower()]
        fresh_hits = [o for o in hits if offer_freshness(o, now) in ("fresh", "expiring")]
        result.append({"name": name, "offers": len(hits),
                       "fresh_offers": len(fresh_hits),
                       "ok": bool(fresh_hits)})
    return result


def _delta(current, previous):
    if current is None or previous is None:
        return None
    return round(current - previous, 1) if isinstance(current, float) else current - previous


def build_daily_report(data: dict, now: datetime | None = None,
                       thresholds: dict | None = None) -> dict:
    now = now or parse_dt(data.get("generated_at")) or datetime.now(timezone.utc)
    limits = thresholds_config(thresholds or data.get("thresholds"))
    coverage = coverage_metrics(data)
    offers = data.get("offers") or []
    freshness = freshness_metrics(offers, now)
    pending = Counter((p.get("reason") or "unknown") for p in data.get("pending") or [])
    automation = data.get("automation") or {}
    last_cycle = parse_dt(automation.get("last_cycle_at"))
    silence_min = (round((now - last_cycle).total_seconds() / 60.0, 1)
                   if last_cycle else None)
    cooldowns = {s: until for s, until in (automation.get("cooldowns") or {}).items()
                 if (parse_dt(until) or now) > now}
    watch = watchlist_status(data, offers, now)

    previous = (data.get("previous") or {}).get("metrics") or data.get("previous") or {}
    prev_cov = previous.get("coverage") or {}
    prev_fresh = previous.get("freshness") or {}
    deltas = {
        "with_publishable": _delta(coverage["with_publishable"], prev_cov.get("with_publishable")),
        "at_zero": _delta(coverage["at_zero"], prev_cov.get("at_zero")),
        "hole_cells": _delta(coverage["hole_cells"], prev_cov.get("hole_cells")),
        "coverage_pct": _delta(coverage["coverage_pct"], prev_cov.get("coverage_pct")),
        "fresh_pct": _delta(freshness["fresh_pct"], prev_fresh.get("fresh_pct")),
        "active_offers": _delta(freshness["active_offers"], prev_fresh.get("active_offers")),
    }

    alerts: list[dict] = []

    def alert(severity, code, message):
        alerts.append({"severity": severity, "code": code, "message": message})

    if coverage["source"] == "missing":
        alert("critical", "data_missing_coverage",
              "Nessun dato copertura nell'export: report non affidabile.")
    if not offers:
        alert("critical", "data_missing_offers",
              "Nessuna offerta nell'export: freschezza non verificabile.")
    if freshness["unknown_age"]:
        alert("warning", "unknown_age",
              f"{freshness['unknown_age']} offerte senza timestamp del gate leggibile.")
    if freshness["fresh_pct"] is not None and freshness["fresh_pct"] < limits["min_fresh_pct"]:
        alert("critical", "freshness_below_target",
              f"Offerte fresche {freshness['fresh_pct']}% < obiettivo {limits['min_fresh_pct']}%.")
    if freshness["stale"]:
        alert("warning", "stale_offers",
              f"{freshness['stale']} offerte oltre il gate di freschezza (spariscono dal sito).")
    if freshness["expiring"]:
        alert("warning", "expiring_offers",
              f"{freshness['expiring']} offerte in scadenza nelle prossime ore.")
    if (coverage["coverage_pct"] is not None
            and coverage["coverage_pct"] < limits["min_coverage_pct"]):
        alert("info", "coverage_below_target",
              f"Copertura {coverage['coverage_pct']}% < obiettivo Fase 1 "
              f"{limits['min_coverage_pct']}% ({coverage['with_publishable']}/"
              f"{coverage['variants']}).")
    if (deltas["with_publishable"] is not None
            and deltas["with_publishable"] <= -limits["coverage_drop_alert"]):
        alert("critical", "coverage_drop",
              f"Copertura in calo di {-deltas['with_publishable']} varianti vs ieri.")
    for store, counts in freshness["per_store"].items():
        if counts.get("active") and not counts.get("fresh") and not counts.get("expiring"):
            alert("critical", "store_no_fresh_offers",
                  f"Retailer {store}: nessuna offerta fresca.")
    for item in watch:
        if not item["ok"]:
            alert("critical", "watchlist_missing",
                  f"Prodotto test {item['name']}: nessuna offerta fresca.")
    if silence_min is None:
        alert("warning", "automation_unknown",
              "Ultimo ciclo automazione non noto nell'export.")
    elif silence_min > limits["max_automation_silence_min"]:
        alert("critical", "automation_silent",
              f"Automazione ferma da {silence_min} minuti "
              f"(limite {limits['max_automation_silence_min']}).")
    for store, until in sorted(cooldowns.items()):
        alert("info", "retailer_cooldown",
              f"Retailer {store} in cooldown fino a {until} (blocco rispettato, mai bypass).")

    severity_rank = {"critical": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: severity_rank[a["severity"]])
    status = ("critical" if any(a["severity"] == "critical" for a in alerts)
              else "warning" if any(a["severity"] == "warning" for a in alerts)
              else "ok")
    summary_line = (
        f"MONITOR {now.date().isoformat()} status={status} "
        f"coverage={coverage['with_publishable']}/{coverage['variants']} "
        f"({coverage['coverage_pct']}%) holes={coverage['hole_cells']} "
        f"fresh={freshness['fresh_pct']}% stale={freshness['stale']} "
        f"expiring={freshness['expiring']} pending={sum(pending.values())} "
        f"alerts={len(alerts)}"
    )
    return {
        "date": now.date().isoformat(),
        "generated_at": now.isoformat(),
        "status": status,
        "thresholds": limits,
        "metrics": {"coverage": coverage, "freshness": freshness,
                    "pending_by_reason": dict(pending.most_common()),
                    "pending_total": sum(pending.values()),
                    "automation": {"last_cycle_at": automation.get("last_cycle_at"),
                                   "silence_min": silence_min,
                                   "cycles_24h": automation.get("cycles_24h"),
                                   "promoted_24h": automation.get("promoted_24h"),
                                   "cooldowns": cooldowns},
                    "watchlist": watch},
        "deltas_vs_previous": deltas,
        "alerts": alerts,
        "summary_line": summary_line,
    }


def should_run_daily(last_report_date: str | None, now: datetime) -> bool:
    """Idempotenza giornaliera: una sola esecuzione per data (UTC del worker;
    il ledger usa `date` come chiave, un riavvio non duplica il report)."""
    return last_report_date != now.date().isoformat()


def render_markdown(report: dict) -> str:
    cov = report["metrics"]["coverage"]
    fresh = report["metrics"]["freshness"]
    auto = report["metrics"]["automation"]
    deltas = report["deltas_vs_previous"]

    def fmt(value, suffix=""):
        return "n/d" if value is None else f"{value}{suffix}"

    def delta(key, suffix=""):
        value = deltas.get(key)
        if value is None:
            return ""
        sign = "+" if value > 0 else ""
        return f" ({sign}{value}{suffix} vs ieri)"

    lines = [
        f"# ScentHunter — monitoraggio {report['date']} ({report['status']})",
        "",
        f"- Copertura: **{fmt(cov['with_publishable'])}/{fmt(cov['variants'])}** "
        f"varianti ({fmt(cov['coverage_pct'], '%')}){delta('coverage_pct', ' pt')}, "
        f"a zero {fmt(cov['at_zero'])}, celle buco {fmt(cov['hole_cells'])}",
        f"- Freschezza: **{fmt(fresh['fresh_pct'], '%')}** fresche su "
        f"{fresh['active_offers']} offerte attive "
        f"(fresche {fresh['fresh']}, in scadenza {fresh['expiring']}, "
        f"scadute {fresh['stale']}, eta' ignota {fresh['unknown_age']})",
        f"- Pending: {report['metrics']['pending_total']} "
        + (", ".join(f"{r}={n}" for r, n in
                     list(report['metrics']['pending_by_reason'].items())[:5]) or "nessuno"),
        f"- Automazione: ultimo ciclo {fmt(auto['last_cycle_at'])}, "
        f"silenzio {fmt(auto['silence_min'], ' min')}, "
        f"cicli 24h {fmt(auto['cycles_24h'])}, promozioni 24h {fmt(auto['promoted_24h'])}",
        "- Prodotti test: " + ", ".join(
            f"{w['name']} {'OK' if w['ok'] else 'MANCANTE'} "
            f"({w['fresh_offers']}/{w['offers']} fresche)"
            for w in report["metrics"]["watchlist"]),
        "",
        "## Alert",
    ]
    if report["alerts"]:
        lines += [f"- [{a['severity']}] {a['message']}" for a in report["alerts"]]
    else:
        lines.append("- Nessuno.")
    if fresh["expiring_offers"]:
        lines += ["", "## In scadenza (prime 20)"] + [
            f"- {o['store']} · {o['title'] or o['variant_id']} · {o['age_hours']}h"
            for o in fresh["expiring_offers"]]
    lines += ["", f"`{report['summary_line']}`", ""]
    return "\n".join(lines)
