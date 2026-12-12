# Monitoraggio giornaliero copertura/freschezza

Obiettivo: ogni giorno un report automatico dice se copertura sale,
offerte restano fresche e automazione gira — senza controlli manuali di
Piero e senza aspettare che un prodotto test sparisca dal sito.

## Cosa misura

- **Copertura**: varianti con offerta pubblicabile / totale, a zero,
  celle buco variante×retailer, % e delta vs ieri. Obiettivo Fase 1 ≥60%.
- **Freschezza**: offerte attive fresche / in scadenza (20–24h, API.SH
  10–12h) / scadute / età ignota, % fresca (obiettivo Fase 0 ≥95%),
  per retailer, con elenco prime 20 in scadenza/scadute.
- **Gate veri**: `captured_at < 24h`; API.SH `provider_fetched_at < 12h`.
  Out-of-stock fresco conta come fresco (resta pubblicabile). Dato
  mancante = `n/d` + alert, mai stimato.
- **Pending** raggruppati per motivo, **automazione** (ultimo ciclo,
  silenzio, cicli/promozioni 24h, cooldown retailer rispettati),
  **prodotti test** Hawas Kobra e Liquid Brun presenti e freschi.
- **Alert** critical/warning/info: freschezza sotto obiettivo, copertura
  in calo vs ieri, retailer senza offerte fresche, prodotto test
  mancante, automazione silenziosa >60 min (ciclo 15 min), dati mancanti.

## Integrazione (da fare in attivazione, non in questo staging)

1. Worker Fase 0: una volta al giorno (`should_run_daily`, chiave ledger
   = data, idempotente ai riavvii) costruisce l'export da
   `diagnosis_summary()` + offerte attive + stato automazione + report
   di ieri (`previous`), chiama `build_daily_report`, salva report e
   `summary_line` nel ledger.
2. Consegna: log/ledger subito; notifica a Piero solo su critical (o
   digest giornaliero se lo chiede) — niente spam a ogni ciclo.
3. Config `config/monitor.example.json` resta `enabled:false` finché
   integrazione e primo report live non sono verificati. Soglie clampate
   in codice: una config sbagliata non spegne gli alert.

## Schema export JSON (script CLI)

```json
{
  "generated_at": "2026-12-12T12:00:00+00:00",
  "variants": [{"id": 1, "publishable_by_store": {"sabina-es": 1}}],
  "coverage": {"variants": 548, "with_publishable": 54, "at_zero": 494, "hole_cells": 78},
  "offers": [{"store": "parfumzentrum-de", "title": "Liquid Brun 100 ml",
              "captured_at": "...", "availability": "in_stock",
              "active": true, "publishable": true, "source": "scraping"}],
  "pending": [{"reason": "no_candidates", "store": "sabina-es"}],
  "automation": {"last_cycle_at": "...", "cycles_24h": 90,
                 "promoted_24h": 12, "cooldowns": {}},
  "previous": {"metrics": {"coverage": {}, "freshness": {}}},
  "watchlist": ["Hawas Kobra", "Liquid Brun"]
}
```

`variants` oppure `coverage` (output diagnosi esistente): basta uno dei due.

Uso manuale/CI: `python -m scripts.daily_monitor_report export.json`
(exit 1 se warning/critical, `--json` per output macchina,
`--out report.md` per salvare il markdown).

## Limiti onesti

- Questo staging è logica pura + CLI: non legge DB e non invia notifiche.
  L'uscita è raggiunta solo quando il worker produce il report da solo
  per più giorni e gli alert critical arrivano davvero.
- La % fresca esclude le età ignote dal denominatore ma le segnala:
  un export senza timestamp non può risultare "verde".
