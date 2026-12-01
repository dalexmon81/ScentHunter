# Fase 0 — fotografia tecnica ScentHunter (24 novembre 2026)

**Stato: IN CORSO — nessuna cancellazione o modifica dei dati di produzione effettuata durante questa verifica.**

Questa fotografia separa ciò che è stato verificato da ciò che resta da dimostrare. Non costituisce ancora il via libera alla Fase 1.

## 1. Repository GitHub

Riferimento: repository `dalexmon81/ScentHunter`, branch `main`, commit `18bfe7f51144520c30e75214eff8e03c7a748adb`.

Inventario del tree GitHub:
- 390 voci complessive nel tree.
- 221 file Python.
- 55 workflow GitHub Actions.
- 90 file di test.
- Frontend legacy concentrato in `frontend/index.html` (917.721 byte).
- 25 file nella cartella `tools/diagnostics` e 2 script in `tools/debug`.

Componenti principali:
- Runtime PostgreSQL attuale: `backend/postgres_main.py`, `backend/app/`, `backend/app/workers/postgres_worker.py`.
- Componenti legacy ancora presenti: `backend/main.py`, `backend/catalog_engine.py`, `backend/product_matcher.py`, `backend/product_catalog.json`, `backend/family_registry.json`, `backend/offer_engine/` e `backend/scrapers/`.
- Il repository contiene quindi due generazioni di runtime. La presenza di un file non dimostra che sia usato in produzione.

## 2. Fly.io — produzione

App corretta: `scenthunter`, hostname `scenthunter.fly.dev`, regione primaria `ams`.

Configurazione versionata in `fly.toml`:
- Processo `app`: `uvicorn postgres_main:app`.
- Processo `worker`: `python -m app.workers.postgres_worker`.
- Coda: PostgreSQL.
- PostgreSQL obbligatorio; nessun fallback SQLite nel runtime canonico.
- Nessun mount di volume dichiarato in `fly.toml`.

Verifiche registrate:
- Il deploy del commit `58cc05c5d178c8ed0402f9ce1e4844afd69ead65` ha completato il deploy Fly, il seed del catalogo, i controlli di salute e la verifica della ricerca pubblica.
- La stessa esecuzione è terminata con esito complessivo negativo soltanto nel controllo successivo della coda discovery Deloox: il job giornaliero esistente era stato riutilizzato dal meccanismo idempotente e il controllo pretendeva erroneamente un job creato negli ultimi 10 minuti.
- Correzione del controllo: PR #908, merge `fdedba7de9e2826601f5e5a6f96467e20e5cd9fa`.
- Correzione del controllo read-only che attendeva un deploy anche per modifiche ai soli workflow: PR #909, merge `18bfe7f51144520c30e75214eff8e03c7a748adb`.
- L'audit read-only successivo ha confermato che la salute del catalogo PostgreSQL è `ready`. La ricerca di prova `Dior Sauvage` ha però restituito 0 prodotti e 0 offerte: il controllo è stato quindi reso più severo e deve usare una query di prova che abbia offerte pubblicabili.

Inventario Fly registrato il 24/11 alle 07:24, prima dell'ultimo deploy:
- 1 macchina app avviata.
- 1 macchina worker avviata.
- 1 macchina worker standby ferma.
- 3 volumi elencati, tutti senza macchina collegata.
Il deploy successivo ha aggiornato le tre macchine. È richiesta una nuova fotografia post-deploy per confermare lo stato corrente di macchine e volumi.

## 3. Neon — rami e database

Sono presenti più rami distinti. Non vanno trattati come se fossero un unico database.

| Ramo | Database | Brand | Profumi | Varianti | Negozi | Offerte | Storico prezzi | Raw |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `production` (default) | `neondb` | 73 | 3.579 | 853 | 0 | 0 | 0 | 0 |
| `offer-first-postgres-cutover` | `scenthunter_offerfirst` | 65 | 1.403 | 556 | 10 | 163 | 9.026 | 48.700 |
| `phase0-verified-backup-2026-11-24-compute` | `scenthunter_offerfirst` | 65 | 1.403 | 556 | 10 | 163 | 8.582 | 48.100 |
| `phase0-restore-drill-2026-11-24` | `scenthunter_offerfirst` | 65 | 1.403 | 556 | 10 | 163 | 8.882 | 48.400 |

Il ramo Neon predefinito `production` che è stato ispezionato non contiene righe in `stores` o `offers`. Il ramo `offer-first-postgres-cutover` contiene invece il catalogo operativo. La verifica Fly ha confermato PostgreSQL e catalogo pronto, ma l'hostname/database esatti della connessione Fly devono essere riportati nella fotografia post-deploy: non si deve dedurre il ramo soltanto dal nome.

I rami di backup e restore drill esistono e risultano `ready`. I conteggi di storico, raw e coda sono diversi perché gli snapshot sono stati creati in momenti differenti; non si dichiara uguaglianza completa dei dati senza un confronto dedicato.

## 4. Negozi — differenza tra obiettivo e realtà

Il documento `docs/PHASE_0_BASELINE_SCOPE.md` richiede nove negozi:
`bplatz`, `deloox`, `easycosmetic`, `notino`, `orioudh`, `parfumcity`, `parfumzentrum`, `perfumemarket`, `sabina`.

Nel registro del ramo operativo risultano invece:
- **6 attivi:** Bplatz, Deloox.be, Easycosmetic.de, Notino.fr, Parfum-Zentrum.de, Sabina.
- **4 inattivi:** Deloox International, Deloox Spain, Deloox Luxembourg, Deloox Netherlands.
- **3 negozi richiesti ma assenti dal registro:** Orioudh, Parfumcity, Perfumemarket.

Non si deve modificare il requisito da nove a sei per far passare il controllo: la differenza va risolta e approvata esplicitamente.

Per Notino, il gate rigoroso di freschezza non ha trovato offerte eleggibili nella fotografia esaminata. Le offerte presenti avevano timestamp sorgente troppo vecchi. Non si devono aggiornare artificialmente i timestamp per superare il gate.

## 5. Blocco reale della baseline Fase 0

Il workflow `Phase 0 - live retailer baseline (read-only)` è fallito il 24/11 alle 07:35 con:

`Baseline start returned HTTP 404`

La causa è architetturale:
- Gli endpoint `/admin/phase0/baseline/...` sono definiti nel vecchio `backend/main.py`.
- Fly avvia `backend/postgres_main.py`, che non include quegli endpoint.
- Il vecchio `backend/phase0_baseline_worker.py` usa una coda SQLite in `/data/phase0/phase0_jobs.sqlite3`.
- Il processo worker Fly attuale è `app.workers.postgres_worker`, non il vecchio worker Phase 0.
- La fotografia Fly precedente mostrava i volumi senza VM collegata; `fly.toml` non dichiara un mount per quel vecchio archivio.

**Conclusione:** non basta rilanciare il workflow e non è corretto riattivare il vecchio worker SQLite. La baseline deve essere adattata al runtime PostgreSQL oppure realizzata come report read-only direttamente sul catalogo PostgreSQL. Prima va chiarito il perimetro corretto dei nove negozi.

## 6. Frontend

Il file `frontend/index.html` è un singolo file di circa 918 KB. Il runtime attuale `postgres_main.py` reindirizza `/` e `/frontend` a `/catalog-demo`. Il frontend legacy va quindi considerato distinto dall'interfaccia servita dal runtime PostgreSQL, finché non viene verificato il contrario.

## 7. Cosa manca per dichiarare conclusa la Fase 0

1. Completare la fotografia post-deploy Fly di macchine, volumi e connessione Neon (solo hostname e nome database; mai credenziali).
2. Identificare formalmente il ramo Neon usato da Fly e spiegare perché il ramo default `production` è privo di offerte.
3. Risolvere la differenza tra i nove negozi richiesti e i sei attivi più tre assenti.
4. Sostituire la baseline SQLite non più collegata al runtime con una verifica PostgreSQL read-only, senza scrivere dati o riattivare il vecchio worker.
5. Verificare ogni scraper/connector e le sue dipendenze prima di classificarlo come riutilizzabile, da modificare o da ritirare.
6. Completare il confronto logico dei backup e del restore drill.
7. Consegnare l'inventario finale con evidenze e criteri di accettazione.

**Regola di sicurezza:** nessun componente legacy viene cancellato e nessun volume/database viene eliminato finché dipendenze, uso effettivo e possibilità di ripristino non sono stati verificati.


## 8. Operational update — 2026-12-01

This section supersedes earlier store-count snapshots where they conflict with
the newer read-only PostgreSQL baseline. It does not change the nine-retailer
acceptance scope.

### 8.1 Latest official PostgreSQL baseline

Workflow: `Phase 0 - PostgreSQL live retailer baseline (read-only)`  
Run: `46577287110`  
Snapshot time: `2026-12-01T04:39:24.885582+00:00`  
Result: **FAIL**.

- 9/9 required store records are present.
- 7 stores are active.
- 177 total offers; 177 active.
- 64 offers are publishable.
- Catalog: 65 brands, 1,403 fragrances, 556 product variants.

| Retailer | Active offers | Publishable offers | Baseline interpretation |
|---|---:|---:|---|
| bplatz | 28 | 28 | Covered |
| deloox | 7 | 7 | Covered |
| easycosmetic | 1 | 1 | Covered |
| notino | 108 | 0 | Offers persisted, freshness gate blocks publication |
| orioudh | 2 | 0 | Quarantined |
| parfumcity | 0 | 0 | Blocking coverage gap |
| parfumzentrum | 7 | 4 | Partially publishable |
| perfumemarket | 0 | 0 | Store inactive |
| sabina | 24 | 24 | Covered |

The sole baseline coverage blocker is the active ParfumCity store with zero
persisted offers. Notino and Orioudh remain important publishability warnings,
but are not the baseline's zero-offer active-store blocker.

### 8.2 ParfumCity bounded pilot

After explicit user authorization, PR #1037 configured the three approved
search terms — `Hawas Ice`, `Liquid Brun`, and `9 PM Night Out` — and
bounded the pilot to one discovery with at most 10 fetch jobs.

Workflow run `46577896089` failed at the retailer request:
`HTTP 429` for a ParfumCity product endpoint, with `Retry-After: 60s`.
The discovery did not complete and generated no fetch jobs. A read-only
operational database check confirmed the ParfumCity store remains active with
zero offers. Do not repeatedly retry during the retailer's rate-limit window.
Do not classify this pilot as successful or increase the job limit.

### 8.3 Notino verified GTIN pilot and freshness gate

The targeted authorized CJ/VIV bootstrap promoted four reviewed Dior Sauvage
EDP GTIN records (30, 60, 100 and 200 ml) into the operational database.
The source `source_updated_at` values on those records were around
`2026-11-30T09:34:xxZ`, while the records were promoted on 2026-12-01 around
04:36 UTC. The captured/source timestamps therefore remained older than the
12-hour public freshness threshold; they were not rewritten to the promotion
time.

The public diagnostic workflow `46576980175` failed because public search
exposed only the 100 ml size instead of all four reviewed sizes. This is
consistent with the existing freshness gate excluding the older source
records; it is not evidence that the canonical variant mappings are wrong.
A read-only SQL check on 2026-12-01 confirmed recent promoted Notino raw rows
still carry source timestamps from 2026-11-30 around 09:34 UTC and their
corresponding offers remain active in storage.

Historical conclusion for the retired CJ/VIV route only: do not lower the
12-hour freshness threshold or manually restamp old feed records. These old
CJ/VIV records do not satisfy the current Notino acceptance requirement,
which is a persisted offer fetched from the public Notino.fr storefront.

### 8.4 Current Phase 0 decision

**Phase 0 remains IN PROGRESS and does not pass.** The current blockers and
remaining proof obligations are:

1. ParfumCity must persist at least one valid offer after the retailer permits
   requests again.
2. Notino must run through the public Notino.fr storefront connector and
   persist at least one active, currently publishable offer with matching
   offer/raw source markers and a product-page observation timestamp. Existing
   CJ/VIV records are historical and do not satisfy this source-specific gate.
3. The restore clone at schema `0007_catalog_identity` has now passed clone,
   count and selected referential-integrity checks, documented in
   `docs/PHASE_0_RESTORE_DRILL_AUDIT.md`. The application-level read-only API
   smoke on that `0007` clone is still pending, as are independent logical
   export/restore and documented RPO/RTO.
4. Rerun the official read-only live baseline after the coverage issue is
   resolved and retain the new artifact.

No Phase 1 work is authorized by this update. Do not start Phase 1 until the
Phase 0 acceptance gates are demonstrated and the user explicitly authorizes
the next phase.


## 9. Notino source-freshness root-cause evidence — 2026-12-01

A further read-only inspection was performed after the 2026-12-01 baseline.

### 9.1 What the source timestamp actually represents

The Notino CJ/VIV parser reads the product-item `last_updated` (or fallback
`lastupdated` / `updated_at`) field. It deliberately does not substitute the
feed download time or ingestion time. The source record retained for
`CHDSVGM_AEDP10` contains:

- `last_updated = 2026-11-30T01:34:37.030-08:00`
- normalized UTC source timestamp: `2026-11-30T09:34:37.030Z`
- external product ID: `CHDSVGM_AEDP10`
- GTIN: `3348901368247`

This confirms that the 09:34 UTC value comes from the source product record,
not from a local clock conversion bug or from the time the bootstrap ran.

### 9.2 Database-wide Notino timestamp check

On the operational branch `br-red-night-ba3reqhp`, database
`scenthunter_offerfirst`, a read-only aggregate over Notino raw records
returned:

- 9,135 rows with status `promoted`.
- Newest non-null source timestamp:
  `2026-11-30T09:34:56.315Z`.
- Oldest non-null source timestamp:
  `2026-11-23T09:34:29.968Z`.
- 40,545 rows with no source timestamp.
- Zero rows with a non-null source timestamp inside the 12-hour freshness
  window at the time of the query.

This means the immediate blocker is not simply the four Dior GTIN mappings:
the latest source timestamp currently persisted across the Notino raw dataset
is older than the publication freshness window. The feed needs genuinely
newer product-level `last_updated` evidence.

### 9.3 Correct next action

Wait for / obtain an updated authorized CJ/VIV feed snapshot containing
product-level `last_updated` values inside the existing freshness window,
then re-run only the four reviewed GTIN validation and public-search
diagnostics. If the source feed continues to expose old timestamps, raise the
feed freshness issue with the affiliate-feed provider / Notino contact.

Do not:
- replace source timestamps with download or ingestion timestamps;
- change the 12-hour publication threshold;
- promote old staged rows as fresh;
- run a full Notino discovery or broad re-ingestion to try to manufacture
  freshness.

No production data or configuration was changed during this diagnostic.


## 10. ParfumCity pilot retry-state safety check — 2026-12-01

A read-only check of the operational queue after pilot run
`46577896089` found the exact discovery job
`bd7647fd-f831-4dec-b06a-56ca603bf46e` still in `queued` state:

- Stage: `discover`
- Attempts: 1 of 5
- `available_at`: `2026-12-01T04:45:33.164Z`
- Last error: ParfumCity HTTP 429 with `Retry-After: 60s`
- No fetch jobs were generated by this pilot.

The active Fly worker uses the PostgreSQL queue. The current
`SCENTHUNTER_QUEUE_MIN_CREATED_AT` setting in `fly.toml` is
`2026-11-23T08:27:00Z`; the pilot job was created after that cutoff and is
therefore eligible for automatic claiming once available. The job remaining
queued at the time of this check is not proof that it is permanently paused.

**Safety action:** no queue row was changed, deleted, reset, or retried during
this inspection. Because the original one-discovery pilot has already been
attempted and the remaining row can be retried by the worker, obtain explicit
operator approval before either marking this exact job terminally failed or
allowing a further ParfumCity attempt. Do not enqueue another discovery and do
not increase the fetch cap.


## 11. ParfumCity pilot job terminally stopped — 2026-12-01

**Correction to section 10:** following explicit operator authorization, the
single pilot discovery job `bd7647fd-f831-4dec-b06a-56ca603bf46e` was changed
from `queued` to terminal `failed` in the operational PostgreSQL queue.

The update was guarded by the exact job UUID, stage `discover`, prior status
`queued`, and `attempts = 1`. The database returned the updated row:

- Status: `failed`
- Attempts: 1 of 5 (no additional attempt)
- Finished at: `2026-12-01T05:01:02.394Z`
- Last error retains the original HTTP 429 and records the operator-authorized
  terminal stop.

A subsequent read-only verification confirmed the same terminal status and
that ParfumCity still has zero active persisted offers. No other queue rows,
stores, offers, or configuration were changed by this operation. No new
discovery or fetch job was created.


## 12. Notino production source decision — 2026-12-01

The user clarified that Notino research must not use the CJ feed. This
supersedes the historical CJ/VIV remediation notes in sections 8.3 and 9:
those sections describe the old feed-backed offers only and are not the
current production acceptance path.

PR #1043, `phase0/notino-public-storefront-ingestion`, implements the new
Catalog-First path:

- bounded search queries against the public Notino.fr storefront;
- re-fetch of each exact product page before publication;
- explicit EUR price evidence and explicit in-stock/out-of-stock state;
- a product-page observation timestamp, distinct from a retailer-authored
  update timestamp;
- canonical matching, shared validation and PostgreSQL offer persistence;
- direct Notino product URLs in public catalog results, with no CJ click URL;
- retired CJ/VIV production import and monitor workflows.

The Phase 0 baseline now separately counts active, currently publishable
offers whose offer source and raw-page source both identify
`notino_public_storefront` and whose product-page observation timestamp is
present. Old CJ/VIV offers cannot satisfy that gate.

The focused PR CI passed the backend unit suite, Notino parser/catalog tests,
workflow YAML validation, PostgreSQL compatibility and canonical discovery
regressions. GitHub-hosted runner probes did not return usable Notino public results
(HTTP 403 on one probe and zero discovered candidates on another), so that
environment-specific egress is not used as the release gate. The Fly deployment runs the bounded pilot from the production worker's
network instead. It caps the run at two product pages, validates all pages
before opening a database connection, uses the shared canonical
matching/validation and offer-persistence path, and creates no queue jobs. If
no page is fully verified, the pilot exits without production DB writes. It
passes only when at least one resulting offer is currently publishable and
visible in canonical catalog search.

The ParfumCity pilot job
`bd7647fd-f831-4dec-b06a-56ca603bf46e` is verified in terminal `failed`
state after one HTTP 429 attempt; it cannot be automatically retried. ParfumCity
still has zero persisted offers, so the retailer-coverage gate remains open.

The restore clone remains verified at revision `0007_catalog_identity`, but
the application-level read-only API smoke on that clone, independent logical
backup/restore, and an approved RPO/RTO recovery procedure remain outstanding.

**Phase 0 remains open. Phase 1 has not started.**


## GitHub-hosted Notino access and Fly verification — 2026-12-01

The read-only public-storefront smoke from a GitHub-hosted runner received
HTTP 403 from the Notino search endpoints. This is runner-network evidence,
not proof that the Fly worker in Amsterdam is blocked. Repeated GitHub-hosted
requests have been disabled to avoid hammering the retailer.

The production deploy workflow now runs one read-only Notino public-storefront
smoke from the started Fly worker after deployment: one configured query,
maximum two exact product-page fetches, no database access and no queue writes.
A failure is reported as a warning and leaves the Notino Phase 0 acceptance
gate open. The actual acceptance gate still requires an active, publishable
offer persisted with source `notino_public_storefront`.
