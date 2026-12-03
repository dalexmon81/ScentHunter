# Fase 1 — audit organizzazione repository (29 novembre 2026)

## Stato e perimetro

- Repository: `dalexmon81/ScentHunter`
- Base analizzata: `main` al commit `2c07ccf2b043f94c6b85531b83fd1179b7cffda4`
- Branch di verifica: `phase1-import-cycle-audit-20261129`
- PR di verifica: #1003 — audit import circolari e correzione del confine Notino
- Nessuna modifica a Neon, Fly, segreti, database, dati di produzione, schedulazioni o processi runtime.
- Nessun file legacy, scraper, catalogo JSON o worker è stato eliminato o spostato.

La Fase 1 aveva già una base di estrazione dei domini nel repository. Questo audit aggiorna le evidenze e non replica la precedente PR #918: il suo branch storico è antenato di `main` e non contiene commit esclusivi rispetto al ramo principale.

## Runtime effettivi

La configurazione corrente identifica come runtime di produzione:

- API: `backend/postgres_main.py`, avviato dal `Dockerfile` e da `fly.toml`.
- Worker: `backend/app/workers/postgres_worker.py`, avviato come processo separato in `fly.toml`.
- API PostgreSQL: `backend/app/api/catalog_search.py`, con ricerca in `backend/app/search/catalog.py`.

`backend/main.py` non è l'entrypoint Fly corrente. È il vecchio monolite FastAPI, con route di compatibilità, funzioni legacy, import di `catalog_engine` e `product_matcher`, montaggio opzionale del Next Engine e numerosi endpoint diagnostici. Misura 229.524 caratteri / 5.282 righe nella revisione analizzata.

## Classificazione dei componenti

| Componente | Ruolo e dipendenze confermate | Decisione |
|---|---|---|
| `backend/postgres_main.py` | Entry point API PostgreSQL; monta i router catalogo e baseline | Mantenere come runtime API |
| `backend/app/workers/postgres_worker.py` | Worker PostgreSQL; usa queue, task registry, runtime handler, connettori e servizi applicativi | Mantenere come runtime worker |
| `backend/app/api`, `app/search`, `app/db` | API, ricerca catalogo e accesso DB | Mantenere; non spostare durante questa fase |
| `backend/app/catalog` | Normalizzazione canonica di brand, profumi, concentrazioni e formati | Mantenere come implementazione canonica |
| `backend/app/matching` | Matching PostgreSQL canonico e adattatore fallback legacy | Mantenere; il fallback resta transitorio |
| `backend/app/offers`, `app/pricing`, `app/monitoring` | Ingestion/persistenza offerte, refresh prezzi, salute connettori | Mantenere come implementazioni canoniche |
| `backend/app/discovery`, `app/extraction`, `app/repositories` | Dispatch/paginazione, fetch prodotto, persistenza run | Mantenere; repository ORM ancora incrementale |
| `backend/app/connectors` | Contratto connettori e adattatori per scraper/feed esistenti | Mantenere; non duplicare i parser |
| `backend/catalog_engine.py` | Monolite catalogo SQLite: discovery, URL, parsing, refresh, persistenza e helper legacy; 339.966 caratteri / 7.615 righe | Preservare; estrarre per responsabilità, mantenendo gli import di compatibilità |
| `backend/product_matcher.py` | Matcher legacy di identità/famiglie; 140.052 caratteri / 3.200 righe; usato da `main.py` e test | Preservare; nessuna sostituzione completa dimostrata |
| `backend/scenthunter_next_engine/` | 26 moduli: catalog repository, canonical matcher, normalizzazione offerte, aggregazione, runtime, audit e strumenti CLI | Preservare; runtime preview opt-in e fallback ancora presenti |
| `backend/offer_engine/refresh_worker.py` | Worker legacy separato, non configurato come processo Fly e disabilitato di default dal flag | Conservare inattivo; candidato a completamento o ritiro solo dopo verifica dei consumatori |
| `backend/scrapers/` | 13 moduli scraper individuati nel grafo: Bplatz, Deloox, Sabina, Easycosmetic, Parfumzentrum, Orioudh, ParfumCity, PerfumeMarket e Notino | Preservare; sono parser riutilizzati dagli adattatori |
| `tools/diagnostics/`, `tools/debug/` | Diagnostica e strumenti manuali separati dal runtime applicativo | Mantenere; non spostare/eliminare senza scansione di workflow, test e procedure operative |
| `backend/scripts/` | Import, seed, backfill, controlli e strumenti operativi | Mantenere separati dal codice runtime |

### Dipendenze legacy verificate

- `main.py` importa `ProductMatcher`, `catalog_engine` e, in modo condizionale, `scenthunter_next_engine.runtime`.
- `catalog_engine.py` è usato da `main.py`, `catalog_family_coverage.py`, percorsi di shadow/diagnostica Next Engine, script, test e helper Notino.
- `product_matcher.py` è ancora richiamato dal vecchio main e dai test di regressione. Il grafo statico mostra quattro collegamenti locali: uno dal main e tre dai test.
- `app.matching.legacy_fallback` importa `NextEngineService` solo dentro l'adattatore. Il matching PostgreSQL canonico resta prioritario.
- `app.connectors.notino_feed` usa `scrapers.notino.affiliate_feed`: è un adattamento del parser/feed esistente, non una seconda implementazione indipendente.
- `app.connectors.legacy_scrapers` carica dinamicamente i parser attraverso una mappa di moduli. Questi riferimenti dinamici non sono tutti rappresentati come import statici.
- `backend/offer_engine/refresh_worker.py` non ha importatori locali nel grafo statico e non compare in `fly.toml`. Il file importa però `offer_engine.runtime`, che non esiste nel tree Python analizzato. Non va attivato: il worker è incompleto nella revisione corrente.
- `backend/phase0_baseline_worker.py` è un altro worker legacy, distinto dal worker PostgreSQL corrente.

## Duplicazioni e confini di compatibilità

Le seguenti coppie non sono duplicazioni di logica: i vecchi percorsi `app.services.*` sono shim di re-export verso un'unica implementazione canonica:

- `app.models.normalization` → `app.catalog.normalization`
- `app.services.canonical_matching` → `app.matching.canonical_matching`
- `app.services.ingestion_persistence` → `app.offers.persistence`
- `app.services.connector_ingestion` → `app.offers.ingestion`
- `app.services.offer_refresh` → `app.pricing.offer_refresh`
- `app.services.connector_health` → `app.monitoring.connector_health`
- `app.services.bplatz_phase2_adapter` → `app.offers.bplatz_adapter`

Questi shim vanno mantenuti finché tutti i consumatori esterni e non versionati non sono esclusi. Anche `requirements.txt` e `backend/requirements.txt` risultano identici nella revisione letta; non ne viene rimosso nessuno perché i contesti di build/test possono riferirsi a percorsi diversi.

## Import circolari e controllo statico

Il precedente audit AST non calcolava i componenti ciclici e non segnalava correttamente un modulo relativo mancante. In questa PR sono stati aggiunti:

1. rilevamento dei componenti fortemente connessi (cicli statici);
2. rilevamento dei target di import relativi non presenti;
3. test per cicli, dipendenze acicliche e moduli relativi mancanti.

Il primo grafo aggiornato ha individuato il ciclo:

`catalog_engine` ↔ `scrapers.notino.affiliate_feed`

La causa era il caricamento lazy delle funzioni pure di validazione URL Notino dal modulo feed, mentre il feed importa a sua volta helper SQLite da `catalog_engine`. La correzione sposta il lato di validazione URL sul modulo puro già condiviso `app.connectors.notino_links`. Il feed mantiene i suoi percorsi di persistenza/ricerca legacy; non è stato riscritto.

### Evidenza aggiornata

- Workflow: `Phase 1 Python import graph audit`
- Run: [46226536794](https://github.com/dalexmon81/ScentHunter/actions/runs/46226536794)
- Artifact: `scent-hunter-backend-import-graph`, ID `15295983563`
- SHA-256 artifact: `4b8abacd450cbde6b545e5912abca2bd6e405fa8fba47440434ae2fb15c6a842`
- Moduli Python backend: **205**
- Collegamenti locali: **482**
- Errori di sintassi: **0**
- Cicli statici: **0**
- Import relativi irrisolti: **1** — `offer_engine.refresh_worker.py:16`, target `offer_engine.runtime`.

Il singolo import relativo irrisolto è stato rilevato solo dopo aver corretto l'auditor. Non viene nascosto né trattato come errore del runtime di produzione, perché il worker Offer Engine non è configurato nel runtime Fly. Resta però un difetto certo se si tenta di avviare quel worker.

**Limiti:** il grafo è statico, limitato a `backend/`. Non dimostra l'esecuzione di tutti i rami condizionali, non risolve tutti gli import assoluti, non cattura ogni `importlib`/plugin dinamico e non sostituisce un trace runtime. I workflow e i test coprono ulteriori riferimenti, ma non equivalgono a una prova di ogni percorso operativo.

## Verifiche CI

Sul commit che contiene la correzione del ciclo sono risultati completati con successo:
- audit import graph e relativi test;
- Next Engine Shadow Integration;
- Hydration Regression Tests;
- Deloox offline completion checks.

I workflow Bplatz isolato, compatibilità PostgreSQL usa-database-disposable e parser regression sono stati avviati dal PR; i loro risultati vanno letti dai rispettivi run prima di dichiarare l'intera suite verde. Le verifiche live condizionali saltate restano **skipped**, non pass.

## Decisione finale Fase 1

**Completato per il perimetro di organizzazione, classificazione e mappatura non dipendente da Neon:**
- runtime attuali distinti dal monolite legacy;
- domini applicativi e responsabilità documentati;
- moduli legacy, Next Engine, Offer Engine, scraper e diagnostica classificati;
- shim di compatibilità distinti da duplicazioni reali;
- ciclo statico Notino/catalogo rimosso;
- auditor migliorato e import relativo mancante dell'Offer Engine esplicitamente rilevato;
- nessuna cancellazione, spostamento massivo o cutover.

**Non autorizzato:** merge della PR, deploy Fly, riavvio, modifica di segreti, migrazioni, seed, cutover o modifiche PostgreSQL.

**Neon resta l'unico gate infrastrutturale sospeso per le attività successive.** La presenza del worker Offer Engine incompleto è una condizione legacy già classificata e non un'azione da risolvere con Neon; non viene nascosta né attivata.


## Inventario diagnostica e parser — dettaglio verificato

### Diagnostica e debug fuori dal runtime

- `tools/diagnostics/`: 24 script Python più README.
  - Trace/runtime: `diagnose_two_scrapers.py`, `diagnose_sabina_runtime.py`, `diagnose_easycosmetic_trace.py`.
  - Deloox: `diagnose_deloox_scraper.py`, `diagnose_deloox_frontier_path.py`, `verify_deloox_discovery_patch.py`.
  - Sabina: `diagnose_sabina_search.py`, `diagnose_sabina_search_stream.py`, `diagnose_sabina_legacy_crawl.py`, `diagnose_sabina_real_seeds.py`, `diagnose_sabina_legacy_sparam.py`, `diagnose_sabina_variants_readonly.py`, `diagnose_sabina_catalog_variants_read_only.py`, `diagnose_sabina_variant_queue_read_only.py`, `diagnose_sabina_refresh_parser_read_only.py`, `diagnose_sabina_variant_runtime_read_only.py`, `diagnose_sabina_persistence_path_read_only.py`, `diagnose_sabina_variant_callpath_read_only.py`.
  - Easycosmetic: `diagnose_easycosmetic_variants_readonly.py`, `diagnose_easycosmetic_variant_discovery.py`, `diagnose_easycosmetic_de_variants_readonly.py`, `diagnose_easycosmetic_refresh_handoff.py`.
  - Parfumzentrum: `diagnose_parfumzentrum_hawas_gap.py`.
  - Recovery: `recover_stale_parser_errors.py`.
- `tools/debug/`: `debug_deloox.py`, `debug_sabina.py`, più README.
- Questi file sono strumenti manuali/operativi, non servizi da importare nel runtime PostgreSQL. Non sono stati cancellati né spostati.
- Il vecchio `backend/main.py` aggiunge esplicitamente `tools/diagnostics` a `sys.path` e prova a montare i router diagnostici in un unico blocco `try/except`. La nuova API di produzione `postgres_main.py` non monta quei router: non considerarli endpoint del runtime attuale.

### Parser e collegamenti dinamici

- Il grafo AST contiene 13 moduli sotto `scrapers`: 11 moduli implementativi e 2 `__init__.py`, appartenenti a 9 gruppi di rivenditori.
- `app.connectors.legacy_scrapers` seleziona dinamicamente i parser tramite `SCRAPER_MODULES` e `importlib.import_module`; tali collegamenti non sono tutti visibili come normali import statici.
- Notino usa un adattatore dedicato `app.connectors.notino_feed` che riutilizza `scrapers.notino.affiliate_feed`; non è una seconda copia del parser.
- `backend/main.py` ha anche il caricamento dinamico `importlib.import_module(f"scrapers.{store}.scraper")` per il vecchio percorso di ricerca.

### Verifica dei percorsi di compatibilità

I sette shim `app.services.*` e `app.models.normalization` re-esportano le implementazioni canoniche. Il grafo mostra che alcuni sono usati ancora da test e che altri hanno consumatori runtime; per esempio:
- il vecchio percorso di normalizzazione è richiamato da un test;
- il vecchio matching service è richiamato da un test;
- gli shim di ingestion/persistence, refresh e health sono ancora usati dai test e re-esportati verso il nuovo dominio;
- `app.services.bplatz_phase2_adapter` non ha importatori locali nel grafo attuale, ma resta uno shim economico da conservare fino alla verifica dei consumatori esterni.
La presenza di un percorso di compatibilità non significa che la logica sia duplicata. Non rimuovere gli shim in questa fase.

## Validazione CI aggiornata sul codice della PR

Il controllo del codice della PR ha completato con successo:
- Phase 1 Python import graph audit — run `46226626896`.
- Next Engine Shadow Integration — run `46226626900`.
- Hydration Regression Tests — run `46226626948`.
- Bplatz Phase 2 worker wiring isolated tests, disposable SQLite — run `46226626941`.
- Phase 2 PostgreSQL compatibility su database CI usa-e-getta — run `46226626915`.
- Deloox offline completion checks — run `46226536766`.
- Backend parser regression — run `46226536800`, job `parser-regression`, conclusione success.

Nel workflow parser:
- test catalog hydration: pass;
- Notino feed e staging catalog seed regression: pass;
- Notino public fallback smoke read-only: pass;
- Notino persistence profiling test: pass;
- verifiche live PerfumeMarket, ParfumCity, Easycosmetic e Orioudh: skipped per condizioni del workflow;
- i due controlli live CJ feed: skipped.
I controlli skipped non sono considerati prove di accettazione live dei rivenditori.

Questi risultati non provano la connettività Neon o il funzionamento del DB di produzione: il test PostgreSQL usa un database isolato CI. Nessun deploy o test con scrittura sul database di produzione è stato eseguito.
