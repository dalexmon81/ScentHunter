# ScentHunter Fase 0 — automazione (12 dicembre 2026)

Decisione Piero: macchina Fly sempre accesa ~7 €/mese + automazione,
massima resa minima spesa.

## Cosa cambia
1. **fly.toml**: una sola macchina 1GB sempre accesa
   (`auto_stop_machines="off"`, `min_machines_running=1`) con app+worker
   insieme. Prima: due process group = due macchine 2GB, app in auto-stop
   (uccideva batch/refresh), worker mai in auto-stop. Costo atteso
   ~$6,95/mese contro ~$26/mese di due macchine 2GB sempre accese.
   Se OOM: `memory="2gb"` (~$13,19/mese) = nuova decisione di spesa.
2. **Worker automatici** (`app/workers/automation.py`, thread nel worker):
   ogni 30 minuti un ciclo alterna fill-holes/discovery (chunk 5 target,
   max 8 minuti, 2s tra fetch, cap 60 fetch) sui soli 3 retailer fissi,
   riusando `scripts/coverage_discovery_batch.py`. Cursore per modo
   persistito in `automation_state`: riavvio = riprende, mai da capo.
   Retailer che blocca (429/anti-bot) → cooldown 6h, mai bypass.
   Ogni ciclo scrive esiti in `automation_ledger`.
3. **Refresh**: già schedulato ogni 30 minuti sulle offerte >12h,
   in scadenza prima; cap ridotto 200→50/ciclo (rate retailer, 1GB).
4. **Diagnosi giornaliera**: copertura + pending per motivo in log e
   ledger, una volta al giorno UTC.
5. **Storico prezzi**: già scritto a ogni promozione
   (`app/offers/persistence.promote_offer`) e refresh
   (`app/pricing/offer_refresh.refresh_offer_observation`) nella tabella
   `price_history` esistente. Nessuna modifica: il differenziatore si
   accumula in silenzio da subito, costo zero.
6. **Migrazione 0009**: tabelle `automation_state` + `automation_ledger`
   (idempotente, downgrade incluso). Gira nel release_command Fly.

Kill switch: `SCENTHUNTER_AUTOMATION_ENABLED=0`.
Tarature via env: `SCENTHUNTER_AUTOMATION_CYCLE_MINUTES`,
`SCENTHUNTER_AUTOMATION_MAX_MINUTES`, `SCENTHUNTER_AUTOMATION_CHUNK`.

## Uscita fase
7 giorni senza lanci manuali, copertura in salita da sola (da 42/548),
diagnosi giornaliera nel ledger. Se la copertura non sale, il ledger
dice il motivo pending dominante: si corregge quello, non si spendono
altri soldi.

## Rischi noti
- 1GB con app+worker+batch: possibile OOM sotto carico; mitigazione
  chunk piccoli, cap fetch, thread unico. Fallback 2GB con decisione.
- Neon: worker sempre attivo aumenta CU-hours; quota esaurita fino al
  1° gennaio può bloccare DB (e quindi automazione) fino ad allora.
- Primo deploy: la migrazione 0009 deve passare nel release_command;
  se fallisce, il deploy si ferma prima di toccare l'app live.
