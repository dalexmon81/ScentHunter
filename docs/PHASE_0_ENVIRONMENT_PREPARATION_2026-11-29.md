# Fase 0 — preparazione e sicurezza dell'ambiente

**Data rilevazione:** 2026-11-29  
**Repository:** \`dalexmon81/ScentHunter\`  
**Branch di riferimento:** \`main\`  
**Modalità:** inventario statico GitHub + controlli locali dell'ambiente.  
**Vincolo:** nessun accesso a Neon; nessuna modifica a database o produzione; nessun workflow avviato; nessun deploy.

## 1. Repository e punto di partenza

- Repository esistente e non archiviato.
- Branch predefinito: \`main\`.
- HEAD rilevato: \`1847033aae08c9d2e50479a2e947e330a3088c20\`.
- Data commit HEAD: 2026-11-28 07:13:24 UTC.
- Messaggio HEAD: \`Keep Neon restore smoke manual-only\`.
- Protezione branch \`main\`: attiva (\`protected=true\`).
- Branch elencati dall'API: 164 (100 nella prima pagina, 64 nella seconda).
- PR aperte rilevate: 26. Venticinque hanno base \`main\`; la PR #870 ha base \`fix/public-postgres-catalog-ingestion-2026-11-22\`.

### Punto di ripristino codice

Il branch \`backup/phase0-pre-migration-2026-11-28\` esiste e punta allo stesso commit HEAD di \`main\`:

\`1847033aae08c9d2e50479a2e947e330a3088c20\`.

È quindi un'istantanea Git completa del repository a quella revisione. Il branch di backup non risulta protetto: non cancellarlo, non riscriverlo e non usarlo per lo sviluppo.

### Branch di sviluppo

- Sorgente di verità: \`main\`.
- Sviluppo ordinario: un branch dedicato creato da \`main\`, una modifica logica per branch, PR verso \`main\`.
- Branch documentale di questa Fase 0: \`docs/phase0-environment-preparation-20261129\`.
- Branch di lavoro separato già creato per la correzione SH-16: \`fix/legacy-partial-discovery-status-20261129\`. Non è un branch di backup e non va confuso con il branch documentale.
- Confronto eseguito: `refactor/catalog-first-architecture` è divergente da `main` (394 commit ahead e 439 behind); `refactor/catalog-first-architecture-reconciled-20261120` è divergente (6 ahead e 436 behind); `phase1-catalog-boundary-tests-2026-11-24` è 137 commit behind. Nessuno di questi è una base sicura per il lavoro corrente. La base corretta è `main` al commit `1847033aae08c9d2e50479a2e947e330a3088c20`; creare branch tematici da questo commit e integrare tramite PR.

### PR aperte rilevate

#992, #990, #989, #988, #987, #986, #985, #984, #983, #936, #927, #926, #902, #870, #864, #863, #861, #838, #819, #817, #815, #808, #807, #806, #805, #801.

Prima di intervenire su un'area coperta da una di queste PR, confrontare patch e branch per evitare duplicazioni o regressioni. Nessuna PR è stata chiusa, aggiornata o integrata durante questa Fase 0.

## 2. Copie dei JSON legacy

I due file sono stati preservati nel branch documentale sotto \`backups/phase0-2026-11-29/\`, riutilizzando i blob Git originali: non sono stati ricreati a partire da una copia parziale.

| File originale | Percorso snapshot | Blob SHA originale | Dimensione |
|---|---|---|---:|
| \`backend/product_catalog.json\` | \`backups/phase0-2026-11-29/product_catalog.json\` | \`0f896c98f0bab7ea4b550e3c6ae1d95f47ae166f\` | 1,244,924 byte |
| \`backend/family_registry.json\` | \`backups/phase0-2026-11-29/family_registry.json\` | \`36b811dca50955bc5f630c19545b3fac1d46bfb5\` | 23,653 byte |

Gli stessi blob SHA sono presenti anche nel branch \`backup/phase0-pre-migration-2026-11-28\`. Il contenuto è quindi identico a quello di \`main\` al commit di riferimento. Non sono stati modificati i file legacy originali.

## 3. Inventario GitHub Actions

Sono presenti **63 file workflow** sotto \`.github/workflows/\`. L'inventario dei nomi è stato ricavato dall'albero Git; sono stati inoltre letti i workflow che hanno impatto diretto su deploy, migrazioni, database e restore.

### Elenco completo dei 63 workflow

- \`backend-parser-regression.yml\`
- \`bplatz-fixture-capture.yml\`
- \`bplatz-gtin-backfill-apply.yml\`
- \`bplatz-liquid-brun-offline-tests.yml\`
- \`bplatz-live-discovery-readonly.yml\`
- \`bplatz-notino-gtin-crosscheck.yml\`
- \`bplatz-persistence-integration.yml\`
- \`bplatz-phase2-adapter-isolated.yml\`
- \`bplatz-phase2-worker-wiring.yml\`
- \`bplatz-size-regression.yml\`
- \`bplatz-store-seed-isolated.yml\`
- \`bplatz-user-observation.yml\`
- \`catalog-first-normalization.yml\`
- \`catalog-worker-queue.yml\`
- \`controlled-legacy-sqlite-rollback.yml\`
- \`controlled-parser-error-recovery.yml\`
- \`deloox-be-offline-completion.yml\`
- \`deloox-be-single-live-pilot.yml\`
- \`fly-pilot-notino-ingestion.yml\`
- \`fly-pilot.yml\`
- \`fly-postgres-legacy-catalog-approved-apply.yml\`
- \`fly-postgres-seed-readonly-diagnosis.yml\`
- \`fly-runtime-code-audit.yml\`
- \`fly-runtime-identity-audit.yml\`
- \`fly.yml\`
- \`hydration-regression.yml\`
- \`live-next-engine-shadow.yml\`
- \`neon-restore-readonly-smoke.yml\`
- \`next-engine-shadow.yml\`
- \`notino-canonical-discovery.yml\`
- \`notino-catalog-diagnostics.yml\`
- \`notino-cj-feed-diagnose.yml\`
- \`notino-cj-feed-import.yml\`
- \`notino-cj-production-feed-monitor.yml\`
- \`orioudh-currency-evidence.yml\`
- \`parfumcity-endpoint-diagnostic.yml\`
- \`parfumcity-targeted-production-pilot.yml\`
- \`perfumemarket-runtime-check.yml\`
- \`phase-0-admin-operations.yml\`
- \`phase-0-live-baseline.yml\`
- \`phase-0-smoke-test.yml\`
- \`phase-0-status-probe.yml\`
- \`phase-0-summary-tests.yml\`
- \`phase-0-worker-diagnostics.yml\`
- \`phase-0-worker-log-diagnostics.yml\`
- \`phase-0-worker-machine-history.yml\`
- \`phase1-import-graph-audit.yml\`
- \`phase2-catalog-seed-apply.yml\`
- \`phase2-postgresql.yml\`
- \`phase2-sql-verification.yml\`
- \`phase5-readonly-staging-audit.yml\`
- \`read-only-sql-verification.yml\`
- \`retailer-connector-contract.yml\`
- \`scenthunter-next-db-target-check.yml\`
- \`scenthunter-offerfirst-postgres-dry-run.yml\`
- \`scenthunter-offerfirst-postgres-import-apply.yml\`
- \`scenthunter-postgres-precutover-backup.yml\`
- \`scenthunter-postgres-runtime-cutover.yml\`
- \`scenthunter-production-db-inventory.yml\`
- \`scenthunter-readonly-fly-diagnostics.yml\`
- \`test-next-engine.yml\`
- \`verify-recovery-volume.yml\`
- \`volume-recovery-fork.yml\`

### Workflow con impatto operativo da trattare con cautela

1. **\`fly.yml\`**: trigger automatico \`push\` su \`main\`. Il job esegue il deploy Fly; il file \`fly.toml\` contiene anche il comando di release Alembic. Un merge in \`main\` può quindi avviare un deploy e una migrazione sul database configurato in produzione.
2. **\`phase2-postgresql.yml\`**: trigger \`pull_request\` su percorsi specifici. Crea un servizio PostgreSQL 16 effimero in GitHub Actions, usa il database \`phase2_test\`, esegue Alembic e test/import sul database temporaneo. Non usa Neon come database di test.
3. **\`fly-postgres-legacy-catalog-approved-apply.yml\`**: solo dispatch manuale con stringa di conferma esplicita; contiene un'operazione di scrittura della coda di produzione. Non avviare.
4. **\`phase2-catalog-seed-apply.yml\`, \`scenthunter-offerfirst-postgres-import-apply.yml\`, \`scenthunter-postgres-runtime-cutover.yml\`**: workflow manuali con potenziale impatto sui dati o sul runtime. Non avviare senza revisione del target e autorizzazione esplicita.
5. **\`neon-restore-readonly-smoke.yml\`**: il trigger PR esegue la sola validazione statica; il percorso di smoke test database è manuale e richiede il secret \`RESTORE_DRILL_DATABASE_URL\`. Non avviare durante il blocco Neon.
6. **\`scenthunter-postgres-precutover-backup.yml\`**: workflow dichiarato retired; il job termina intenzionalmente con errore e avvisa che la vecchia procedura SQLite non è valida per il runtime PostgreSQL. Non usarlo come backup.
7. I workflow con nomi \`pilot\`, \`live\`, \`production\`, \`apply\`, \`import\`, \`seed\`, \`backfill\`, \`cutover\`, \`recovery\` o \`machine\` richiedono lettura del file e controllo di branch, input, secret e destinazione prima di ogni dispatch.

**Regola di Fase 0:** nessun workflow è stato avviato o dispatchato manualmente. Dopo i commit di preparazione, l'API GitHub Actions è stata interrogata per ciascuno SHA creato: zero workflow run associati a questi commit. Non risultano quindi esecuzioni automatiche partite dai push dei branch di preparazione.

## 4. Fly.io — configurazione versionata

### Produzione: \`fly.toml\`

- App: \`scenthunter\`.
- Regione primaria: \`ams\`.
- Process group \`app\`: \`postgres_main:app\` tramite Uvicorn sulla porta 8080.
- Process group \`worker\`: \`python -m app.workers.postgres_worker\`.
- HTTP service: espone il solo process group \`app\`.
- Risorse dichiarate: 1 CPU shared, 2 GB RAM.
- Release command: \`alembic upgrade head\` nella directory backend.
- Queue backend: PostgreSQL.
- Il runtime impone PostgreSQL tramite \`SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL=1\`.

**Rischio operativo principale:** il deploy di produzione esegue automaticamente la migrazione Alembic come release command; il worker separato avvia scheduler e consumo coda. Nessun deploy o riavvio è autorizzato come parte della Fase 0.

### Pilot isolato: \`fly.staging.toml\`

- App distinta: \`scenthunter-pilot-20261030\`.
- Database catalogo SQLite su volume \`/data\`.
- Coda SQLite separata.
- Refresh foreground e refresh offerte attive disabilitati.
- Volume dedicato \`scenthunter_pilot_data\`.

È una configurazione distinta dalla produzione, ma non è stata interrogata l'API Fly e non si certifica che l'app o la macchina siano attualmente attive.

### Limite di verifica Fly

Il repository permette di leggere la configurazione dichiarata. Non sono stati letti lo stato delle macchine live, i processi effettivamente in esecuzione, i secret Fly o i log correnti. Questi dati richiedono accesso Fly autorizzato; non si deve dedurre il loro valore dai file versionati.

## 5. API e worker effettivi secondo la configurazione

### API

- Entry point: \`backend/postgres_main.py\`.
- Comando di produzione: \`uvicorn postgres_main:app --host 0.0.0.0 --port 8080\`.
- Router montati: catalog search e Phase 0 baseline.
- La ricerca pubblica è instradata sul catalogo PostgreSQL.

### Worker

- Entry point: \`app.workers.postgres_worker\`.
- I soli stage registrati dal runtime sono \`discover\`, \`fetch\` e \`refresh\`.
- Scheduler discovery giornaliera: Notino e retailer legacy attivi con query approvate.
- Scheduler refresh: ogni 30 minuti, massimo 200 offerte attive per ciclo globale.
- Recupero job stale: ogni 30 secondi.
- Il worker è un process group separato dall'API nel file Fly.

Queste sono le componenti configurate nel repository; l'effettiva presenza e salute delle macchine Fly non è stata verificata.

## 6. Configurazione database

- Variabile preferita: \`SCENTHUNTER_CATALOG_DATABASE_URL\`.
- Fallback esplicito: \`SCENTHUNTER_DATABASE_URL\`.
- Driver PostgreSQL richiesto: psycopg 3.
- In produzione \`SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL=1\` rifiuta SQLite.
- SQLite è consentito solo quando fornito esplicitamente per test isolati o strumenti locali.
- Il valore effettivo della URL non è presente nei file versionati e non è stato letto da secret o da Neon.
- Nessuna credenziale è stata copiata, stampata o modificata.

## 7. PostgreSQL isolato per i test

La configurazione è già presente in \`.github/workflows/phase2-postgresql.yml\`:

- servizio effimero \`postgres:16\`;
- database \`phase2_test\`;
- credenziali CI temporanee definite nel workflow;
- URL limitata a \`127.0.0.1:5432/phase2_test\`;
- migrazioni, import e test vengono eseguiti dentro il job CI sul servizio effimero.

Questo ambiente è separato da Fly e da Neon. Il workflow non è stato avviato in questa Fase 0.

### Limite locale rilevato

Nel runtime locale non sono presenti \`psql\`, \`postgres\`, Docker o Podman. Non è quindi possibile avviare qui un server PostgreSQL locale senza installare e configurare un servizio esterno al repository. Il database isolato è predisposto nel workflow CI, ma non è stato creato né testato in questa sessione.

## 8. Backup e ripristino

### Codice e dati legacy versionati

- Ripristino codice: checkout del branch \`backup/phase0-pre-migration-2026-11-28\` o del commit esatto indicato sopra.
- Ripristino JSON: usare i due file sotto \`backups/phase0-2026-11-29/\` in questo branch, verificando i blob SHA indicati.
- I file originali sotto \`backend/\` non sono stati alterati.

### Database

- Il documento storico \`docs/PHASE_0_RESTORE_DRILL_AUDIT.md\` descrive una verifica read-only del 2026-11-24 su cloni Neon e specifica che tale verifica non dimostra un export logico indipendente né un restore completo.
- La stessa documentazione riportava che la schedule snapshot del branch operativo risultava vuota in quella rilevazione. È un dato storico, non una verifica dello stato attuale.
- Il workflow \`scenthunter-postgres-precutover-backup.yml\` è retired e non costituisce una procedura valida.
- Non è dimostrato nel repository un restore completo da backup logico indipendente a database pulito.
- Lo stato attuale di backup, retention, snapshot e restore Neon non è stato verificato, perché Neon è escluso.

**Conclusione:** backup del codice e dei JSON legacy verificabile; backup/ripristino del database operativo resta un gate aperto prima di migrazioni o cutover.

### Procedura logica PostgreSQL da usare su un target isolato

La procedura seguente è una traccia operativa da validare in CI su un database usa-e-getta prima di considerarla procedura di ripristino approvata. Non è stata eseguita e non contiene URL o credenziali.

1. Definire \`SCENTHUNTER_CATALOG_DATABASE_URL\` solo per il database sorgente autorizzato e \`RESTORE_DATABASE_URL\` solo per un database vuoto e isolato. Non stampare le variabili.
2. Creare un dump custom con client PostgreSQL compatibile:
   \`pg_dump --format=custom --no-owner --no-acl --dbname="$SCENTHUNTER_CATALOG_DATABASE_URL" --file="$BACKUP_FILE"\`.
3. Verificare che il file esista, registrare dimensione e SHA-256 e controllare la leggibilità con \`pg_restore --list "$BACKUP_FILE"\`.
4. Creare un database di ripristino dedicato e vuoto. Verificare nome, host e ruolo prima di procedere.
5. Ripristinare esclusivamente sul target isolato:
   \`pg_restore --no-owner --no-acl --dbname="$RESTORE_DATABASE_URL" "$BACKUP_FILE"\`.
6. Verificare revisione Alembic, conteggi delle tabelle principali, vincoli FK, offerte e price history; confrontare i risultati con il manifest del dump.
7. Eseguire soltanto smoke test read-only API; tenere worker, scheduler, discovery e refresh disabilitati.
8. Conservare dump, checksum, manifest, log senza segreti e durata del test secondo una retention approvata.

Non usare \`--clean\`, \`--create\` o un URL non verificato in un ambiente condiviso o produttivo. Per un restore ripetibile, il target deve essere sacrificabile e identificato in modo indipendente dal sorgente.

## 9. Criteri di arresto

Interrompere immediatamente l'operazione e non tentare retry automatici se si verifica uno dei casi seguenti:

1. La connessione database non identifica con certezza il database isolato atteso.
2. Una URL o un secret punta a produzione, a Neon non autorizzato o a un database non identificato.
3. Un test o uno script tenta di avviare discovery, fetch, refresh, scheduler o worker contro produzione.
4. Una migrazione propone una revisione non approvata, un downgrade, una perdita di dati o un backfill con identità ambigue.
5. I conteggi, i checksum o i riferimenti tra tabelle differiscono senza spiegazione.
6. Il branch di lavoro non discende dal commit approvato di \`main\`, oppure il backup non coincide con gli SHA registrati.
7. Un workflow può deployare, applicare seed, scrivere code/record o modificare macchine/secret.
8. Si rilevano credenziali nei log, output o file da committare.
9. Un test fallisce per ragioni non comprese: non mascherare il problema con retry o modifiche non correlate.
10. Manca un backup verificato o un rollback praticabile prima di qualsiasi operazione irreversibile.

## 10. Stato finale della Fase 0

| Attività | Stato |
|---|---|
| Repository e branch principale | Verificato |
| Commit HEAD registrato | Verificato |
| Branch e PR aperte | Inventario rilevato: 164 branch, 26 PR |
| Branch di sviluppo | Definito: branch dedicati da \`main\` |
| Punto di ripristino codice | Verificato |
| Copie JSON legacy | Salvate nel branch documentale con blob originali |
| Inventario workflow | 63 file censiti; workflow ad alto impatto letti |
| Configurazione Fly | Verificata da file versionati; runtime live non verificato |
| API e worker | Entry point e stage verificati da codice/config |
| Configurazione database | Verificata da codice/config; secret non letti |
| PostgreSQL isolato | Workflow CI PostgreSQL 16 eseguito con successo (run 46120119334) |
| Backup e restore DB | Non certificati; gate aperto |
| Criteri di arresto | Documentati |

### Operazioni non eseguite

- Nessun accesso a Neon.
- Nessuna query, scrittura o migrazione database.
- Nessun workflow GitHub Actions avviato.
- Nessun deploy o comando Fly.
- Nessuna modifica a secret o configurazioni di produzione.
- Nessun nuovo test è stato avviato in questa rilevazione; è stata verificata l'esecuzione CI già completata con successo del 2026-11-28 (run 46120119334).

### Decisione

La preparazione GitHub/codice è completata per tutto ciò che è verificabile senza Neon: repository e branch inventariati, base di sviluppo individuata, snapshot codice/JSON preservati, workflow censiti, configurazione di API/worker/database documentata e PostgreSQL isolato CI già provato con esito positivo.

Restano due verifiche non certificabili con gli accessi disponibili in questa sessione: (1) stato live di macchine/processi/volumi Fly, perché il workflow dedicato è solo `workflow_dispatch` e non è disponibile un'azione diretta Fly; (2) backup e restore del database operativo, perché la procedura versionata è ritirata e non è possibile verificare un backup indipendente senza collegarsi al database sorgente (Neon escluso). Non sono state sostituite queste prove con supposizioni.

**Esito:** Fase 0 completata per tutte le attività eseguibili senza Neon; i due controlli runtime/backup DB restano esplicitamente non verificati. Nessuna migrazione, seed, cutover o deploy è stato eseguito.


## 11. Verifiche supplementari — revisione statica approfondita

Questa sezione integra l'inventario iniziale con la lettura diretta dei file di runtime, delle sette migrazioni Alembic e dei workflow diagnostici. Non comporta accesso a database o macchine.

### 11.1 Dipendenze e runtime

- Runtime container: Python 3.12.14.
- Dipendenze backend bloccate in `backend/requirements.txt`, incluse FastAPI 0.115.0, SQLAlchemy 2.0.44, Alembic 1.17.1 e psycopg 3.2.12.
- API e worker sono processi Fly distinti: Uvicorn per `postgres_main:app`; `app.workers.postgres_worker` per la coda PostgreSQL.
- Il database di produzione richiede PostgreSQL; il modulo `app.db` rifiuta SQLite quando `SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL=1`.
- Configurazione pilot distinta: `fly.staging.toml` punta a un'app e volume separati e usa SQLite; refresh foreground e refresh offerte sono disabilitati nella configurazione versionata.
- Il file `backend/requirements.txt` include anche Celery/Redis, ma il worker di produzione ispezionato usa la coda PostgreSQL. La presenza della dipendenza non prova che Celery o Redis siano servizi attivi.

### 11.2 Revisione delle migrazioni Alembic

Sono presenti sette revisioni, da `0001_initial_catalog_schema` a `0007_catalog_identity`.

- Le revisioni 0001–0006 creano lo schema iniziale, raw ingestion, attributi store/variant, quarantena connector e coda PostgreSQL.
- La revisione 0007 introduce `store_products`, riferimenti da `offers` e `ingestion_raw`, alias normalizzati, GTIN verificati e registri discovery/extraction.
- Le funzioni `downgrade()` eliminano tabelle, indici e/o colonne introdotti dalle revisioni. In particolare, il downgrade di 0007 elimina le nuove tabelle di identità e gli oggetti associati: dopo che questi oggetti contengono dati operativi, il downgrade non deve essere trattato come rollback innocuo.
- Il workflow CI PostgreSQL ha già verificato upgrade, ripetizione idempotente e test di schema/rollback sul database effimero (run 46120119334). Questo non equivale a provare un downgrade o un restore sul database di produzione.
- Prima di un futuro upgrade produttivo occorrono backup indipendente verificato, confronto della revisione Alembic live con `head`, piano di rollback basato su restore e verifica del target.

### 11.3 Workflow diagnostici e trigger

- `scenthunter-readonly-fly-diagnostics.yml`: dispatch manuale; legge stato app, macchine, volumi, nomi dei secret e identità del database, senza operazioni di scrittura.
- `scenthunter-production-db-inventory.yml`: dispatch manuale o validazione PR del workflow; legge topologia Fly, snapshot inventory e file SQLite in modalità read-only. Non crea backup e non modifica il database.
- `fly-runtime-code-audit.yml` e `fly-runtime-identity-audit.yml`: dispatch manuale; eseguono controlli runtime dichiarati read-only. Il secondo richiede conferma esplicita `yes`.
- `phase-0-live-baseline.yml`: oltre al dispatch manuale, ha un trigger push su `main` quando cambiano il workflow, `backend/app/api/phase0_baseline.py` o `backend/postgres_main.py`. Interroga l'endpoint baseline autenticato e read-only, poi conserva un artifact per 30 giorni. Non scrive nel database, ma legge dati di produzione e attende il deploy corrispondente quando cambiano file runtime.
- `fly.yml`: un push/merge su `main` che non sia escluso dai path-ignore può avviare il deploy e il release command Alembic. Questo è il principale confine operativo: ogni merge su `main` va trattato come potenziale rilascio e migrazione DB.
- Nessuno di questi workflow diagnostici è stato avviato durante la revisione supplementare.

### 11.4 Rischi e controlli prima della fase successiva

1. Non fare merge di modifiche applicative su `main` come se fosse un semplice aggiornamento documentale: verificare prima il trigger Fly e il release command Alembic.
2. Non usare `downgrade` come piano di recupero dati dopo l'avvio della nuova ingestion; richiedere un restore provato su database sacrificabile.
3. Mantenere distinti produzione Fly, pilot Fly e PostgreSQL effimero CI; controllare host/database prima di qualsiasi test.
4. Non considerare la presenza di Celery/Redis nelle dipendenze come prova di un'infrastruttura Redis attiva.
5. La baseline live è progettata come read-only e protetta da token, ma il suo output contiene dati dettagliati di catalogo/offerte: conservarlo come dato operativo e non pubblicarlo in repository.



## 12. Verifica runtime live — API e Worker (2026-11-29)

Questa sezione registra due controlli read-only eseguiti su macchine Fly.io di produzione. Non sono stati eseguiti deploy, restart, migrazioni, import, aggiornamenti di secret o scritture sul database.

### 12.1 API — run GitHub Actions #46224887993

- Run: https://github.com/dalexmon81/ScentHunter/actions/runs/46224887993
- Macchina API: `2861625cd341d8`, stato `started`, regione `ams`.
- Immagine: `scenthunter:deployment-01M8DP2T64RQ4SK9V22ATSPZQZ`.
- Configurazione runtime DB: backend `postgresql`, driver `postgresql+psycopg`.
- Host DB: `ep-aged-thunder-ba5bz2vz.c-8.eu-central-1.aws.neon.tech`.
- Nome DB: `scenthunter_offerfirst`.
- `POSTGRES_REQUIRED=1`; URL catalog configurata; URL generale non configurata.
- `STORE_DB_PATH` non impostato.
- I due percorsi SQLite controllati non esistono: `/data/catalog/catalog.sqlite3` e `/data/store_catalog.sqlite3`.

### 12.2 Worker — run GitHub Actions #46225414378

- Run: https://github.com/dalexmon81/ScentHunter/actions/runs/46225414378
- Job: `Inspect production worker without changing it`, job ID `141229260972`, conclusione `success`; tutti i 7 step completati.
- Macchina Worker: `78455def0d0368`, stato attuale `started`, HostStatus `ok`, regione `ams`, process group `worker`.
- Comando runtime: `/app/.venv/bin/python -m app.workers.postgres_worker`.
- Immagine: `scenthunter:deployment-01M8DP2T64RQ4SK9V22ATSPZQZ`.
- Configurazione runtime DB: backend `postgresql`, driver `postgresql+psycopg`.
- Host DB: `ep-aged-thunder-ba5bz2vz.c-8.eu-central-1.aws.neon.tech`.
- Nome DB: `scenthunter_offerfirst`.
- `POSTGRES_REQUIRED=1`; URL catalog configurata; URL generale non configurata.
- `STORE_DB_PATH` non impostato.
- I due percorsi SQLite controllati non esistono: `/data/catalog/catalog.sqlite3` e `/data/store_catalog.sqlite3`.

### 12.3 Confronto e limiti

**Confermato:** API e Worker sono configurati per usare lo stesso endpoint PostgreSQL Neon e lo stesso database `scenthunter_offerfirst`. Entrambi richiedono PostgreSQL e nessuno dei due mostra i file SQLite controllati. Questo controllo legge configurazione e presenza file; non esegue una query SQL e non prova autenticazione, raggiungibilità o integrità dei dati nel database.

**Nota sullo stato macchina:** nei log storici della macchina Worker compare un'uscita con `exit_code=1` il 2026-11-27 05:08:03 UTC, seguita da restart e stato `started` alle 05:08:04 UTC. Al controllo del 2026-11-29 la macchina risulta `started` e HostStatus `ok`. Il run non ha esaminato i log applicativi correnti né certificato la salute funzionale del loop worker; questo evento storico va tenuto presente e approfondito con log applicativi read-only se necessario.

**Nessuna prova di backup DB:** questi run non eseguono dump, snapshot o restore. La verifica indipendente di backup e ripristino PostgreSQL resta un gate aperto e non viene considerata completata.


## 13. Diagnostica log Worker — quota Neon esaurita (2026-11-29)

### Run e artifact

- Workflow run: https://github.com/dalexmon81/ScentHunter/actions/runs/46225645226
- Job: `worker-diagnostics`, job ID `141229977696`, conclusione `success`.
- Artifact: `phase0-worker-diagnostics`, ID `15295917269`, 2 file, retention 30 giorni.
- Artifact URL: https://github.com/dalexmon81/ScentHunter/actions/runs/46225645226/artifacts/15295917269
- Il workflow ha acquisito 100 righe disponibili (non 500) e ha caricato correttamente i file diagnostici. La conclusione success del workflow indica che raccolta e upload sono riusciti; non significa che il Worker applicativo sia sano.

### Errore applicativo effettivamente osservato

Nei log Fly del 2026-11-29 alle 04:37:49 UTC, sulla macchina Worker `78455def0d0368`, compare:

- `psycopg.OperationalError` / `sqlalchemy.exc.OperationalError`.
- Il server PostgreSQL risponde esplicitamente: `Your account or project has exceeded the quota. Upgrade your plan to increase limits.`
- Host interessato: endpoint Neon già identificato per il runtime, `ep-aged-thunder-ba5bz2vz.c-8.eu-central-1.aws.neon.tech`.
- Punto del codice: `backend/app/workers/postgres_worker.py:118`, chiamata `claim_next(worker_id)`; il tentativo di connessione fallisce in `backend/app/workers/postgres_queue.py:160`, entrando in `engine.begin()`.
- Non è un errore di parsing prodotto, SQLite o di autenticazione dimostrato dai log: la causa riportata dal server è il superamento della quota del progetto/account Neon.

### Comportamento del worker secondo il codice versionato

In `backend/app/workers/postgres_worker.py`, se `claim_next()` fallisce prima che un job sia acquisito (`job is None`), il worker registra `PostgreSQL worker loop error` e attende 5 secondi prima di riprovare. Quindi il log è compatibile con un processo Worker che resta avviato ma non riesce a prelevare job dalla coda finché Neon rifiuta le connessioni. Non prova che i job siano processati; al contrario, il tentativo di claim è bloccato dal mancato accesso al database.

### Impatto e confini della prova

- **Confermato:** il Worker non riesce a collegarsi al database e a prelevare job al timestamp del log per quota Neon esaurita.
- **Probabile ma non verificato qui:** anche le funzioni API che richiedono connessioni allo stesso database possono fallire per la medesima quota. Non è stato eseguito un test API in questa diagnostica.
- Lo stato macchina `started` e `HostStatus=ok` rilevato nel precedente run non equivale a salute applicativa: il processo può essere vivo mentre il database è irraggiungibile per quota.
- Nessuna evidenza raccolta dimostra perdita o corruzione di dati; nessuna operazione di scrittura o migrazione è stata eseguita da questa diagnostica.
- Non acquistare crediti, non cambiare piano e non modificare endpoint/secret: l'utente ha esplicitamente escluso spese Neon.

### Decisione operativa aggiornata

1. Sospendere qualsiasi migrazione, seed, import, cutover, deploy o test che richieda Neon.
2. Non avviare retry manuali ripetuti contro Neon: il rifiuto è una condizione di quota esplicita.
3. Conservare l'artifact diagnostico e questo rapporto.
4. Quando la quota torna disponibile senza acquisto, eseguire prima un controllo read-only e controllato di connettività/identità DB; solo dopo valutare una procedura di dump indipendente e restore su database isolato.
5. Prima di dichiarare il Worker operativo, verificare dai log che `claim_next` riesca e che vengano registrati job acquisiti/completati. Il solo stato macchina non basta.

**Stato Fase 0:** la diagnostica runtime ha identificato una causa bloccante reale (quota Neon esaurita). La verifica indipendente backup/restore resta non eseguita. Fase 0 non chiusa.


## 14. Diagnostica API dedicata — workflow aggiunto (2026-11-29)

Per separare i log API da quelli del Worker è stato aggiunto il workflow
`.github/workflows/phase-0-api-log-diagnostics.yml`.

- PR: https://github.com/dalexmon81/ScentHunter/pull/1002
- PR integrata con squash; merge commit: `2c07ccf2b043f94c6b85531b83fd1179b7cffda4`.
- Workflow: https://github.com/dalexmon81/ScentHunter/blob/main/.github/workflows/phase-0-api-log-diagnostics.yml
- Macchina target: API `2861625cd341d8`; non include il Worker.
- Operazioni: `flyctl machine status` e `flyctl logs --instance`; acquisizione massima 500 righe e upload artifact per 30 giorni.
- Nessuna query DB, SSH, scrittura, deploy, restart, modifica secret o modifica del runtime applicativo.
- Trigger: push su `main` limitato al solo file workflow e dispatch manuale.
- Il workflow Fly Deploy esclude `.github/workflows/**` tramite `paths-ignore`; il merge di questo file non avvia il deploy applicativo.

**Limite della verifica:** gli strumenti GitHub disponibili in questa sessione non espongono l'elenco delle run generate da un push né consentono il dispatch manuale. Il workflow è stato verificato nel branch `main` dopo il merge, ma non è stato possibile recuperare un run ID, il relativo artifact o i log API prodotti. Non dichiarare quindi la diagnosi API completata finché il run non risulta concluso con artifact disponibile.

### Stato operativo aggiornato

- API e Worker sono confermati come due macchine Fly distinte, entrambe configurate sullo stesso endpoint Neon.
- Il Worker ha una prova diretta di errore per quota Neon esaurita (sezione 13).
- La causa e l'impatto applicativo sull'API restano da verificare tramite il workflow API dedicato.
- Backup logico PostgreSQL indipendente e restore su database isolato non sono eseguibili finché la quota Neon impedisce l'accesso al database sorgente.
- Nessun acquisto crediti o upgrade Neon è stato eseguito o proposto come prerequisito.

**Decisione:** Fase 0 resta aperta per due gate esterni non completati: (1) recupero e valutazione dell'artifact API; (2) backup indipendente e restore verificato del database PostgreSQL dopo il ripristino naturale dell'accesso Neon. La Fase 1 non deve iniziare prima della chiusura documentata di questi gate, salvo autorizzazione esplicita a procedere con rischio database formalmente accettato.


## 15. Diagnostica API dedicata — quota Neon esaurita (2026-11-29)

### Run e artifact

- Workflow run: https://github.com/dalexmon81/ScentHunter/actions/runs/46225988385
- Commit analizzato: `2c07ccf2b043f94c6b85531b83fd1179b7cffda4` (merge della PR #1002).
- Job: `api-log-diagnostics`, job ID `141231050475`, conclusione `success`; tutti i 5 step completati.
- Artifact: `phase0-api-only-diagnostics`, ID `15296400220`, 3,048 byte, retention fino al 2026-12-29.
- Artifact URL: https://github.com/dalexmon81/ScentHunter/actions/runs/46225988385/artifacts/15296400220
- Il workflow ha acquisito 100 righe API e filtrato 30 righe diagnostiche. La conclusione success certifica la raccolta e il caricamento dell'artifact, non la salute applicativa dell'API.

### Stato macchina e errore applicativo

- Macchina API: `2861625cd341d8`, `State=started`, `HostStatus=ok`, regione `ams`.
- Immagine: `scenthunter:deployment-01M8DP2T64RQ4SK9V22ATSPZQZ`.
- Nei log API del 2026-11-29 alle 04:42:44 UTC compare `psycopg.OperationalError` incapsulato in `sqlalchemy.exc.OperationalError`.
- Il server Neon rifiuta la connessione con il messaggio esplicito: `Your account or project has exceeded the quota. Upgrade your plan to increase limits.`
- Host coinvolto: `ep-aged-thunder-ba5bz2vz.c-8.eu-central-1.aws.neon.tech`, database runtime già identificato come `scenthunter_offerfirst`.
- Lo stack trace mostra il fallimento durante l'acquisizione di una connessione SQLAlchemy/psycopg. Non è un semplice warning né un errore di rete generico: la risposta del server indica il superamento della quota del progetto/account Neon.

### Impatto verificato e correzione della valutazione precedente

La sezione 13 riportava l'impatto sull'API come probabile ma non ancora verificato. Questa run fornisce la prova diretta: **anche l'API non riesce a collegarsi al database condiviso con il Worker** al timestamp dei log.

Quindi:
- **Confermato:** sia il Worker (sezione 13) sia l'API (questa sezione) ricevono un rifiuto di connessione dal medesimo progetto Neon per quota superata.
- **Confermato:** le macchine Fly risultano avviate e gli host risultano sani a livello infrastrutturale, ma questo non dimostra che i servizi applicativi siano funzionali.
- **Impatto funzionale:** le operazioni API che richiedono PostgreSQL non possono completare quando il server rifiuta la connessione. Il Worker non può prelevare job dalla coda in tale condizione.
- **Non dimostrato:** perdita, corruzione o modifica dei dati. Questi log non sono una prova di danno ai dati.
- **Non eseguito:** nessun dump, restore, query di verifica dati o scrittura DB.

### Decisione operativa

1. Non eseguire deploy, restart, migrazioni, seed, import o cutover.
2. Non ripetere connessioni di prova a Neon finché la quota resta esaurita.
3. Non acquistare crediti, non fare upgrade e non modificare endpoint o secret.
4. Conservare entrambi gli artifact diagnostici API e Worker.
5. Quando l'accesso Neon tornerà disponibile naturalmente, effettuare una singola verifica read-only di identità/connettività; solo dopo pianificare dump indipendente, checksum, ispezione del dump e restore su database isolato.
6. Verificare in seguito il recupero applicativo da log: richieste API DB-backed riuscite e Worker capace di acquisire/completare job. Stato `started` da solo non è sufficiente.

### Stato complessivo della Fase 0 — aggiornamento prevalente

Questa sezione aggiorna e prevale sulle formulazioni precedenti che indicavano l'impatto API come non verificato. La diagnostica API è ora completata e ha confermato la stessa causa bloccante rilevata sul Worker.

**Chiusura per ambito:** tutte le attività della Fase 0 non dipendenti da Neon sono completate e documentate. La diagnostica API/Worker è conclusa e ha identificato la causa bloccante; non resta alcuna attività diagnostica GitHub/Fly da eseguire in questa fase.

**Unica eccezione aperta: Neon.** Restano sospesi esclusivamente il controllo read-only di ripristino accesso/identità, il backup PostgreSQL indipendente e il restore verificato su database isolato. Queste attività riprenderanno soltanto quando la quota tornerà disponibile naturalmente, senza acquisti o upgrade.

La Fase 0 è quindi chiusa per tutto l'ambito non-Neon, con una sola eccezione formalmente tracciata. Non significa che il database o i servizi applicativi siano attualmente operativi.


## 16. Chiusura Fase 0 — tutte le attività non-Neon completate

**Decisione di chiusura:** su richiesta dell'utente, la Fase 0 viene dichiarata chiusa per tutte le attività che non dipendono dall'accesso a Neon. Questa sezione è la decisione prevalente in caso di formulazioni storiche precedenti non più aggiornate.

### Attività chiuse

- Inventario repository, branch, PR e workflow.
- Identificazione di `main` come base di riferimento e conservazione del punto di ripristino Git.
- Conservazione dei file JSON legacy con verifica dei blob originali.
- Revisione statica della configurazione Fly, API, Worker, database, queue, migrazioni Alembic e workflow ad alto impatto.
- Verifica del workflow PostgreSQL CI isolato già completato con successo.
- Verifica read-only delle macchine Fly API e Worker, della loro configurazione e dei rispettivi process group.
- Raccolta e analisi dei log applicativi separati di Worker e API.
- Conferma documentata della causa comune: Neon rifiuta connessioni per quota account/progetto superata.
- Aggiornamento del rapporto con run ID, job ID, artifact e prove tecniche.
- Definizione dei criteri di arresto e dei limiti operativi.

Non restano attività di inventario, diagnostica GitHub Actions, revisione statica o raccolta dei log da completare nella Fase 0.

### Unico ambito sospeso: Neon

Restano aperti soltanto questi passaggi, subordinati al ripristino naturale della quota Neon:

1. Verifica read-only di connettività e identità del database.
2. Creazione di un backup PostgreSQL indipendente.
3. Verifica checksum e leggibilità del dump.
4. Restore su un database isolato e sacrificabile.
5. Controllo di schema, revisione Alembic, conteggi, vincoli e price history.
6. Verifica read-only del recupero funzionale API e Worker dopo il ripristino del database.

Questi passaggi non vanno tentati finché Neon continua a rifiutare connessioni. Non acquistare crediti, non effettuare upgrade e non ripetere tentativi di connessione.

### Stato ufficiale

| Ambito | Stato |
|---|---|
| Fase 0 — attività non dipendenti da Neon | **CHIUSA** |
| Neon — accesso e verifica identità | **SOSPESO** |
| Neon — backup indipendente | **SOSPESO** |
| Neon — restore isolato | **SOSPESO** |
| Deploy, migrazioni, seed e cutover | **Non autorizzati** |

**Esito ufficiale:** Fase 0 chiusa per tutte le attività non-Neon. L'unica eccezione residua è il blocco Neon, con backup e restore indipendente ancora da certificare. Questa chiusura amministrativa/tecnica dell'ambito non-Neon non certifica la disponibilità del database e non autorizza deploy, migrazioni, import o cutover.
