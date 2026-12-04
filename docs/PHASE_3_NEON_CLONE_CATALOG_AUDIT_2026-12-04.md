# ScentHunter — verifica catalogo sul clone Neon

**Data verifica:** 2026-12-04  
**Modalità:** esclusivamente lettura SQL (SET TRANSACTION READ ONLY)  
**Esito:** integrità referenziale del catalogo verificata; ricerca SQL su dati canonici verificata; smoke test HTTP dell'API sul clone 0007 ancora da eseguire.

## 1. Clone effettivamente ispezionato

La precedente copia `scenthunter-release-restore-check-2026-11-24` è ferma alla revisione `0006_postgres_ingestion_queue` e non è stata usata come riferimento finale.

La copia di restore più recente attualmente presente nel progetto Neon è:

| Campo | Valore |
|---|---|
| Progetto | Scenthunter |
| Project ID | square-math-01119225 |
| Branch | phase0-restore-test-2026-12-03 |
| Branch ID | br-orange-unit-ba8jyfps |
| Branch padre | offer-first-postgres-cutover (br-red-night-ba3reqhp) |
| Database | scenthunter_offerfirst |
| PostgreSQL | 18 |
| Alembic | 0007_catalog_identity |
| Stato branch | ready |
| Dimensione logica | circa 524 MB |

Il branch è un clone figlio del ramo operativo offer-first-postgres-cutover, non il branch predefinito production. Il clone documentato in precedenza come phase0-restore-drill-2026-12-01 (br-super-union-bazl2yhp) non compare più nell'inventario Neon attuale; per questa verifica è stata quindi usata la copia disponibile del 3 dicembre, che contiene la revisione 0007.

## 2. Schema e volume del catalogo

La revisione è 0007_catalog_identity e sono presenti 20 tabelle applicative, incluse store_products, brand_aliases, fragrance_aliases, product_variant_aliases e product_variant_gtins. Sono presenti 27 vincoli foreign-key.

| Tabella / entità | Righe |
|---|---:|
| brands | 65 |
| fragrances | 1.403 |
| product_variants | 556 |
| stores | 13 |
| store_products | 33.250 |
| offers | 183 |
| price_history | 15.214 |
| ingestion_raw | 102.321 |
| ingestion_runs | 105.821 |
| match_audit | 684 |
| product_variant_gtins | 12 |
| brand_aliases | 0 |
| fragrance_aliases | 0 |
| product_variant_aliases | 0 |
| discovery_runs | 0 |
| extraction_runs | 0 |

## 3. Associazioni e integrità referenziale

**Esito positivo sui collegamenti verificati:**

- Tutti i 33.250 record store_products hanno uno store valido.
- I 167 store_products in stato active sono tutti collegati a una ProductVariant; nessun record attivo è rimasto senza variante.
- Gli altri 33.083 record sono in stato discovered: sono riferimenti scoperti non ancora promossi a identità canoniche, non offerte pubblicate.
- Nessun ingestion_raw ha uno store mancante, una relazione store_product_id rotta, uno store diverso da quello del relativo StoreProduct, o una variante inesistente.
- Tutte le 183 offerte hanno store, variante e record raw esistenti.
- Per tutte le 183 offerte il record raw è promoted, punta alla stessa variante e allo stesso store dell'offerta, e c'è un MatchAudit corrispondente.
- Nessun record PriceHistory orfano: 0 riferimenti a offerte inesistenti.

Le 183 offerte sono distribuite così:

| Retailer | Offerte |
|---|---:|
| Notino FR | 108 |
| Bplatz | 28 |
| Sabina ES | 24 |
| Deloox BE | 7 |
| Easycosmetic DE | 7 |
| Parfumzentrum DE | 7 |
| Orioudh | 2 |

181 offerte appartengono a retailer con stato active; le 2 offerte di Orioudh sono associate a uno store in stato quarantined, quindi non devono essere pubblicate nella ricerca.

## 4. Verifica della ricerca e delle identità prodotto

Le interrogazioni sul catalogo canonico hanno trovato correttamente questi prodotti e varianti:

| Ricerca | Identità canonica trovata | Risultati retailer nel controllo storico |
|---|---|---|
| Liquid Brun | French Avenue — Eau de Parfum — 100 ml | Bplatz €31,00; Sabina €38,49 |
| Liquid Brun Limited Edition | French Avenue — Extrait de Parfum — 150 ml | Bplatz €38,89 (out of stock); Sabina €46,95 |
| Vulcan Feu | French Avenue — Eau de Parfum — 100 ml | Sabina €40,37 |

**Liquid Brun** e **Liquid Brun Limited Edition** sono due identità distinte: non risultano fuse nella stessa variante. Anche concentrazione e formato sono distinti.

Il controllo storico delle offerte è stato calcolato con riferimento al timestamp 2026-12-03T04:00:00Z, quando i campioni sopra riportati rientravano nella finestra di freschezza. È una verifica SQL di catalogo e collegamenti, non una chiamata HTTP all'API.

## 5. Limite di freschezza: ricerca pubblica al momento della verifica

Il database riportava:

- timestamp DB: 2026-12-04T08:40:17Z;
- offerta più recente: 2026-12-03T03:33:07Z;
- offerte catturate nelle ultime 24 ore: **0**;
- offerte catturate nelle ultime 48 ore: 167.

Il codice backend/app/search/catalog.py esclude dalla ricerca pubblica le offerte più vecchie di 24 ore e mostra un prodotto solo se rimane almeno un'offerta verificata e fresca. Di conseguenza, **una ricerca pubblica eseguita adesso su questo clone deve restituire zero prodotti/offerte pubblicabili**. Questo è coerente con la regola di freschezza; non dimostra un errore di associazione del catalogo.

## 6. Copertura alias e GTIN

Le tre tabelle alias sono presenti ma vuote:

- brand_aliases: 0;
- fragrance_aliases: 0;
- product_variant_aliases: 0.

I 12 record product_variant_gtins risultano tutti con stato legacy; non ci sono GTIN in stato verified.

Quindi la ricerca per nome canonico e le associazioni delle offerte sono state verificate, ma **la copertura di alias e GTIN verificati non è dimostrata da questo clone**.

## 7. Controllo non saltato e smoke test API

Le interrogazioni SQL di questa verifica sono state eseguite direttamente sul branch clone, in transazioni read-only. Non sono state eseguite migrazioni, seed, worker, retry, deploy o scritture. Il branch risultava con written_data_bytes = 0 nell'inventario Neon.

Il workflow GitHub .github/workflows/neon-restore-readonly-smoke.yml è stato aggiornato e integrato in main con la PR #1070 (commit 8a5af6af3a96e47f0e791fa787560e7a20445151). Nelle pull request esegue soltanto la validazione statica, senza esporre segreti; dopo il merge, il push su main ha attivato il controllo API live.

**Run live:** [47301326375](https://github.com/dalexmon81/ScentHunter/actions/runs/47301326375) — conclusione **success**.

Il job ha:
- richiesto la connessione dedicata RESTORE_DRILL_DATABASE_URL;
- verificato current_setting('neon.branch_id') = br-orange-unit-ba8jyfps;
- verificato il database scenthunter_offerfirst, la revisione 0007_catalog_identity, transaction_read_only=on e un ruolo senza privilegi elevati;
- verificato conteggi canonici e collegamenti StoreProduct, Offer, MatchAudit e PriceHistory;
- invocato realmente GET /api/catalog/status e GET /api/catalog/search?q=Liquid%20Brun;
- confermato lo stato catalogo ready, i conteggi canonici coerenti con il database e la ricerca completata con zero offerte pubblicabili, come previsto dallo snapshot senza prezzi freschi nelle ultime 24 ore.

Il job API live non è stato saltato: entrambi i passaggi, validazione statica e test live, sono terminati con successo. Dopo il test, l'inventario Neon ha confermato ancora Written Data: 0 bytes. La run storica 45463636458 del 24 novembre riguardava invece il vecchio clone 0006 e non è stata usata come prova del clone 0007.

## 8. Conclusione

- **PASS:** clone 0007 disponibile e leggibile; schema e conteggi catalogo verificati.
- **PASS:** relazioni StoreProduct → Store, StoreProduct → ProductVariant, Offer → Store/ProductVariant/IngestionRaw/MatchAudit e PriceHistory → Offer senza orfani nei controlli eseguiti.
- **PASS:** ricerca SQL di prodotti canonici e distinzione Liquid Brun / Liquid Brun Limited Edition.
- **ATTENZIONE:** nessuna offerta è fresca entro 24 ore al timestamp corrente del clone; la ricerca pubblica deve quindi restituire zero risultati.
- **ATTENZIONE:** alias vuoti e GTIN tutti legacy.
- **PASS:** smoke API live sul clone 0007, run 47301326375; status e search completati, zero offerte pubblicabili coerenti con la freschezza dello snapshot.

**Nessuna modifica è stata apportata al branch Neon operativo o al branch Neon predefinito production.**
