# Fase 1 — rescue matching nel worker automazione

Stato reale: copertura 54/548 (~10%), uscita Fase 1 ≥60% (≥329).
Pending ~1.096, ~85% correggibile da fatti espliciti già scaricati.

## Cosa fa
Dopo ogni ciclo automazione (15 min, chunk 8, protezioni invariate),
`app.workers.rescue_pass.run_rescue_pass` riprocessa i pending salvati:
zero richieste extra ai retailer, dedupe store+SKU/URL, priorità
cella-buco/variante-a-zero, max 50 pending/ciclo (clamp 100), deadline
60s (clamp 120s), chiavi già viste persistite in `automation_state`
(`rescue_seen_keys`, ultime 500) per non riprovare gli stessi pending
a ogni ciclo. Esito nel ledger ciclo sotto `rescue`
(proposed/promoted/pending/catalog_gap/by_reason/by_store).

## Sicurezza
- Propose-only: `fase1_next_matching.propose_match` propone, promozione
  SOLO via gate `canonical_matching_gate` iniettato. Senza gate = dry-run
  con conteggi, niente promosso.
- Identità esplicita unica (brand/concentrazione/formato); ambiguo,
  conflitto concentrazione (EDP Intense ≠ Parfum Intense), catalog-gap
  restano pending/coda catalogo. Nessuna variante creata, nessun prezzo
  inventato, nessun bypass: retailer in cooldown blocco 6h non riceve
  promozioni nel ciclo.
- Errori gate contati, mai crash del ciclo copertura.
- Kill switch `SCENTHUNTER_RESCUE_ENABLED=0`;
  `SCENTHUNTER_RESCUE_MAX_PENDING`, `SCENTHUNTER_RESCUE_MAX_SECONDS`
  hard-clamped in codice.

## Integrazione richiesta in PR (onesta)
`automation.py` chiama hook su `coverage_discovery_batch`:
`_pending_rows(session)`, `_catalog_variants(session)` e opzionalmente
`canonical_matching_gate(session_factory, row, proposal) -> bool`.
Finché gli hook DB non esistono, il ledger registra
`rescue.skipped = pending_hooks_missing`: nessun finto successo.
Ordine di attivazione: 1) hook export pending/varianti + dry-run 48h,
misurare proposed/pending/catalog_gap reali; 2) collegare gate
canonical_matching; 3) verificare copertura sale oltre il ritmo
rotazione, altrimenti il collo è altrove e va detto con numeri.

`backend/app/catalog/fase1_next_matching.py` in staging è copia identica
a quella già mergiata (PR #1186) per test locali: NON ricaricarla.
Verificare `__init__.py` già presenti in repo prima dell'upload.
