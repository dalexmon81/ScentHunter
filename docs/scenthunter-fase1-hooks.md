# Fase 1 — hook DB pending per rescue worker

Stato reale: copertura 54/548 (~10%), uscita Fase 1 ≥60% (≥329).
Il rescue worker (PR #1187) era inerte: `automation._run_rescue`
registrava `rescue.skipped=pending_hooks_missing`. Questi hook lo
attivano senza nuove richieste ai retailer.

## Hook aggiunti a `scripts/coverage_discovery_batch.py`
- `_pending_rows(session, limit=500)` — sola lettura: pending
  `ingestion_raw` dei soli 3 retailer fissi attivi
  (Sabina/Parfumzentrum/Easycosmetic), più recenti prima, export
  limitato (clamp 1000). Forma riga = quella di
  `fase1_next_matching`/`rescue_pass` (store, sku, brand, title,
  concentration, size_ml, url, reason, updated_at); alias campi come
  `app.offers.normalization`. Nessun fatto inferito: mancante = None.
- `_catalog_variants(session)` — sola lettura: tutte le varianti
  (id, brand, name, concentration, size_ml) + alias fragranza solo
  `verified`/`legacy` (mai pending/rejected: un alias non verificato
  non deve agganciare identità).
- `canonical_matching_gate(session_factory, row, proposal) -> bool` —
  unico percorso di scrittura, fail-closed, una transazione. Promuove
  solo se TUTTO vale: retailer fisso attivo; riga raw ancora pending;
  evidenza <24h (critico: `promote_offer` timbra `captured_at=now`,
  promuovere evidenza vecchia falserebbe la freschezza — resta
  pending e la rinfresca la rotazione); `resolve_canonical_variant`
  ri-decide da zero sul record arricchito solo con concentrazione/
  formato espliciti della proposta e risolve alla STESSA variante
  proposta; prezzo EUR >0 con `currency_explicit`, disponibilità
  esplicita, URL assoluto (`normalize_offer` + gate `promote_offer`).
  Qualsiasi dubbio = False, riga pending, nessun crash del ciclo.

## Sicurezza / regole ferme
- Nessun bypass protezioni, nessun prezzo/offerta inventato, nessuna
  variante creata, ordinamento mai toccato. Deloox/Bplatz/Notino
  esclusi dal rescue (allowlist identica alla copertura).
- Il rescue resta propose-only: senza gate = dry-run; con gate la
  promozione passa comunque dal matcher canonico esistente, il rescue
  non promuove mai da solo.
- Kill switch invariato: `SCENTHUNTER_RESCUE_ENABLED=0`.

## Attivazione e misura (onesta)
1. Verificare diff vs `main` prima dell'upload: base staging =
   copia locale `copertura/discovery-fix` (12 dic 06:00), il file su
   main può essere avanzato (offset/automazione) — in quel caso
   trapiantare solo la sezione "rescue worker DB hooks".
2. Primo ciclo: ledger `rescue` deve passare da
   `skipped=pending_hooks_missing` a conteggi reali
   (considered/proposed/promoted/pending/catalog_gap). Se
   proposed≈0, il collo è identità/pending reali, non gli hook: dirlo
   con numeri, non abbassare i gate.
3. Misurare copertura 48h: deve salire oltre il ritmo rotazione
   (54/548 il 12 dic); gate_rejected/gate_errors nel ledger dicono se
   il matcher canonico è più stretto del rescue.
