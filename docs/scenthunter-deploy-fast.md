# Deploy veloce — seed incrementale

Regola Piero (2026-12-13): massimo 5 minuti per deploy, poi stop/diagnosi/fix.
Il seed catalogo costava ~2m21s silenziosi a ogni deploy, anche a catalogo
invariato: ripercorreva ogni prodotto/variante con query e flush per riga.

## Fix
- `backend/app/catalog/seed_incremental.py` (nuovo, logica pura): impronta
  SHA-256 del catalogo unito (supplementale incluso) + flag store + versione
  seed; hash per prodotto+varianti; piano changed/unchanged/removed; formato
  log progresso.
- `backend/scripts/seed_catalog.py`: nuovo flag `--skip-if-unchanged`.
  - Impronta identica all'ultimo seed riuscito (salvata in
    `automation_state.catalog_seed_fingerprint`) => salta la camminata
    catalogo. Lo seeding degli store gira sempre (economico, contiene la
    guardia anti-riattivazione quarantena). Verifica catalogo invariata.
  - Catalogo cambiato => processa solo prodotti nuovi/cambiati
    (`automation_state.catalog_seed_product_hashes`); rimossi riportati,
    mai cancellati (come prima).
  - Log `SEED_PLAN` subito e `SEED_PROGRESS` ogni 25 prodotti con elapsed,
    `flush=True`: mai più silenzio.
  - Qualsiasi dubbio (stato assente, versione bumpata, flag cambiati) =>
    seed completo. L'ottimizzatore non può rompere il seed: import fallito
    => comportamento precedente.
- `.github/workflows/fly.yml`: step 9 chiama il seed con
  `--skip-if-unchanged`. Nessun gate abbassato (verify e step 15 invariati).

## Atteso
- Primo deploy dopo il merge: seed completo una volta (salva impronta).
- Deploy successivi a catalogo invariato: seed ~secondi invece di 2m21s.
- Catalogo cambiato: tempo proporzionale ai soli prodotti cambiati.

## Onesto
- La base di `seed_catalog.py`/`fly.yml` in staging va confrontata con main
  prima dell'upload (main è avanzato: backfill flag formati ecc.); trapiantare
  solo le aggiunte se differisce.
- Restano altri costi deploy (build immagine, verify, discovery queue):
  se il totale resta sopra 5 minuti, il prossimo taglio è lì, misurato dai
  `STEP9_TIMING` già nei log.
- Bumpare `SEED_VERSION` quando cambiano semantiche/backfill del seed.
