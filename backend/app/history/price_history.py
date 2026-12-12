"""Fase 9 anticipata: storico prezzi pubblico + alert, logica pura.

Regole ferme ScentHunter:
- storico solo da osservazioni vere (price_history accumulata da Fase 0);
  mai interpolare/inventare punti, mai mostrare grafico senza dati veri.
- prezzo confrontabile = totale reale (prodotto+spedizione verificata)
  quando disponibile, altrimenti prezzo prodotto etichettato come tale.
- alert solo su calo reale o ritorno in stock verificato, con soglia
  minima anti-rumore e cooldown; ordinamento/commissione mai coinvolti.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

MIN_POINTS_FOR_CHART = 3
MIN_DROP_EUR = Decimal("1.00")
MIN_DROP_PCT = Decimal("3")
ALERT_COOLDOWN = timedelta(hours=24)

@dataclass(frozen=True)
class Observation:
    variant_id: str
    retailer_id: str
    price: Decimal            # prezzo prodotto EUR, >0
    total: Decimal | None     # totale con spedizione verificata, se nota
    in_stock: bool
    captured_at: datetime

    @property
    def comparable(self) -> Decimal:
        return self.total if self.total is not None else self.price

def _valid(o: Observation) -> bool:
    return o.price > 0 and (o.total is None or o.total >= o.price)

def daily_best(observations):
    """Miglior prezzo comparabile per giorno (UTC), solo in-stock validi.
    Nessuna interpolazione: giorni senza dati restano assenti."""
    by_day = {}
    for o in observations:
        if not o.in_stock or not _valid(o):
            continue
        day = o.captured_at.astimezone(timezone.utc).date()
        cur = by_day.get(day)
        if cur is None or o.comparable < cur.comparable:
            by_day[day] = o
    return [by_day[d] for d in sorted(by_day)]

def history_summary(observations):
    pts = daily_best(observations)
    if len(pts) < MIN_POINTS_FOR_CHART:
        return {"show_chart": False, "points": len(pts),
                "reason": "dati veri insufficienti"}
    prices = [p.comparable for p in pts]
    return {"show_chart": True, "points": len(pts),
            "min": str(min(prices)), "max": str(max(prices)),
            "current": str(prices[-1]),
            "series": [{"day": p.captured_at.date().isoformat(),
                        "price": str(p.comparable),
                        "retailer": p.retailer_id,
                        "total_includes_shipping": p.total is not None}
                       for p in pts]}

@dataclass(frozen=True)
class AlertRule:
    variant_id: str
    email: str
    target_total: Decimal | None = None   # soglia utente, se impostata
    last_sent_at: datetime | None = None

def evaluate_alert(rule: AlertRule, previous, current: Observation,
                   now: datetime):
    """Ritorna motivo alert o None. previous = ultima osservazione nota
    (qualsiasi retailer, miglior comparabile) o None."""
    if not current.in_stock or not _valid(current):
        return None
    if rule.last_sent_at and now - rule.last_sent_at < ALERT_COOLDOWN:
        return None
    if rule.target_total is not None:
        return "target_reached" if current.comparable <= rule.target_total else None
    if previous is None:
        return None
    if not previous.in_stock:
        return "back_in_stock"
    drop = previous.comparable - current.comparable
    if drop >= MIN_DROP_EUR and previous.comparable > 0 and \
            (drop / previous.comparable * 100) >= MIN_DROP_PCT:
        return "price_drop"
    return None
