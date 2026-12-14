# Espansione catalogo arabo controllata

Problema: Orioudh 1172 proposte Shopify, 1 promossa. Catalogo
centrale 61 brand / 516 varianti contro assortimento arabo
(Fragrance World, Paris Corner, Maison Asrar, Gulf Orchid,
Arabiyat Prestige fuori catalogo). Perfumemarket: SKU = GTIN
GS1-valido provato (Liquid Brun UPC 6290360375694 == SKU JSON,
30,99 EUR), ma solo ~20/250 prodotti tipo Perfume.

## Regole

- **Tier A seedabile**: identità esplicita completa (brand,
  fragranza, concentrazione, formato) + GTIN GS1-valido
  Perfumemarket (solo tipo Perfume) oppure stessa identità da
  ≥2 retailer distinti.
- **Tier B revisione**: identità completa singolo retailer senza
  GTIN (Orioudh tipico; il suo SKU non è GTIN). Non seedato.
- **Rifiuti**: incompleto, non-Perfume, GTIN invalido, conflitti
  GTIN/identità, già in catalogo.
- Output formato supplementale esistente (`products`/`variants`,
  come `bplatz_verified_catalog_additions.json`), batch max 200
  (clamp 500), ID deterministici `SH-ARAB-<hash>` per il prodotto e
  `VAR-ARAB-<gtin|hash>` per la variante, evidenza registrata.
  Nessuna offerta/prezzo: solo identità catalogo,
  promozione resta ai gate esistenti.

## Baseline e procedura post-merge

Baseline riferita dal proprietario, 14 Dec 2026 circa 18:10 CET, dopo
seed run #3 e #4: 1.474 prodotti, 633 varianti, 5 store attivi,
246 offerte (`deloox:23`, `easycosmetic:73`, `orioudh:71`,
`parfumzentrum:42`, `sabina:37`), 181 offerte attive non pubblicabili
e 3.241 proposte staged irrisolte. Perfumemarket non compare.
Diagnosi #6: Shopify `too_soon_1x_day`, 0 proposte/0 promosse;
health Perfumemarket `http_429`, 2 errori consecutivi, ultimo successo
07:02:31 UTC, non quarantinato nel report.

Non esiste un replay attendibile delle proposte Shopify non abbinate:
il worker le scarta prima di creare righe staged e il seed pubblico
salva identità, non prezzo e timestamp di cattura. Il nuovo workflow
`Catalog Tier A offer readiness (read-only)` non esegue fetch né apply:
analizza al massimo `cap=200` righe staged, riporta match canonici e
motivi multipli di blocco; il numero escluso dal cap è esplicito.
Un match non dimostra l'esistenza di un'offerta fresca pubblicabile.
Non promuove o aggiorna offerte, neppure se il match è esatto.

La promozione Orioudh può avvenire automaticamente al primo ciclo
Shopify consentito con fetch riuscito ed evidenza fresca: il matcher e
il gate esistenti già vedono le nuove varianti. Un fetch manuale
anticipato aggirerebbe il limite e non è previsto. La finestra è almeno
20 ore dall'ultimo fetch Shopify e non prima del cooldown; orario esatto
nel report se i dati esistono, altrimenti sconosciuto. La pianificazione,
eventuali errori e i gate possono ritardarla ulteriormente. Nessuna
nuova offerta è garantita subito dopo il deploy.

Procedura prevista dopo questa PR (non ancora eseguita):

1. Attendere check verdi, merge e deploy entro 5 minuti.
2. Eseguire `Catalog Tier A offer readiness (read-only)` con `cap=200`.
   Verificare conteggi, blocchi, health, ledger e prossima finestra;
   nessun input apply è disponibile, perché manca evidenza riutilizzabile.
3. Attendere il prossimo ciclo consentito e riuscito; rieseguire lo
   stesso report e confrontare `/api/catalog/status` e `offers_by_store`.
   Non eseguire il seed o fetch diagnostici durante il 429.
   `Catalog matching diagnosis (read-only)` attualmente include un fetch
   pubblico verso entrambi i retailer: non lanciarlo durante il 429.

La diagnosi DB e l'API contano entrambe gli store per `Store.status`:
se prese dallo stesso database nello stesso istante non dovrebbero
discordare. I risultati riportati in momenti diversi non provano la
causa della differenza; confrontare snapshot e database prima di correggere.

### Storico precedente

Aggiornamento produzione del 14 Dec 2026: deploy #2669 riuscito in
3m03s. Diagnosi #5: Perfumemarket era in quarantena dal 14 Dec alle
10:25:39 UTC per `http_status=429`, 5 errori consecutivi e ultimo
successo alle 07:02 UTC. L'attivazione run #6 con
`clear_quarantine=true` è riuscita; live: 6 store attivi, 310 offerte
pubblicate, di cui 68 Perfumemarket, 1.403 prodotti e 548 varianti.

Il seed dry-run run #2 (`apply=false`, `cap=200`) non ha scritto dati:
3.154 pending, nessuna aggiunta o review; 3.151 rifiuti
`brand_not_allowlisted` e 3 `incomplete_identity`. Nella diagnosi #5
i cataloghi pubblici completi contenevano invece 1.172 proposte Orioudh
e 1.134 Perfumemarket (1.257 e 1.653 prodotti rispettivamente).
Il workflow aggiornato raccoglie direttamente questi cataloghi con gli
stessi parser e controlli della diagnosi pubblica, senza mescolarli allo
staging. Riporta raccolte, conteggi per retailer e marca, aggiunte,
review e rifiuti. Una raccolta incompleta è visibile nel dry-run ma
impedisce apply. Anche l'apply raccoglie nuovamente entrambe le fonti.

Baseline riferita al 14 Dec 2026, circa 15:21 CET: 1.403 prodotti,
548 varianti, 5 store attivi, 236 offerte pubblicate
(`deloox:23`, `easycosmetic:69`, `orioudh:71`, `parfumzentrum:40`,
`sabina:33`); Perfumemarket assente dagli store/offerte live.
Diagnosi read-only run #2 (13:06 UTC): 3.077 pending, di cui 9
Perfumemarket con `canonical_product_has_no_declared_variants`; ultimo
ledger Shopify Perfumemarket alle 12:17 UTC: 0 proposte, 0 promosse,
`too_soon_1x_day`, `complete=false`.

Esiti successivi al deploy #2668: il 14 Dec, diagnosi read-only run #4
(14:59 UTC) mostra Perfumemarket `quarantined` e 9 pending. Il workflow
di attivazione run #5 ha rifiutato il marker di quarantena; il fetch
pubblico della diagnosi ha risposto con 1.653 prodotti e 1.134 proposte.
Il seed dry-run run #1 è fallito sul controllo read-only, senza scritture.
Il traceback identifica il ramo PostgreSQL, non quello SQLite.

Sequenza storica della PR #1231 (superata dagli esiti sopra):

1. Attendere check verdi, fare merge e deploy entro 5 minuti.
2. Eseguire il workflow manuale `Catalog Tier A seed` su `main` con
   `apply=false`, `cap=200`; verificare entrambe le raccolte complete,
   aggiunte attese >0, revisione e rifiuti. Se incomplete o senza
   aggiunte, fermarsi e indagare.
3. Solo dopo verifica del dry-run, eseguire lo stesso workflow con
   `apply=true`, `cap=200`. Il cap vale per le varianti; il seed non
   crea offerte e non pubblica le proposte. Verificare che entrambe le
   nuove raccolte siano complete; rivedere counts e ledger.
4. Eseguire `Catalog matching diagnosis (read-only)` e verificare
   `stores`, ledger per retailer e pending; poi controllare
   `/api/catalog/status`, inclusa la presenza di `perfumemarket` in
   `offers_by_store` e i numeri live.
5. La chiave
   `offers_by_store` può indicare zero offerte: controllare il valore,
   il prossimo ciclo Shopify, il limite giornaliero e i motivi nel ledger.
   Tier B resta in revisione fino a evidenza sufficiente.

Il CLI non usa lo staging come sorgente; il conteggio pending è solo
contesto DB. Dati mancanti o ambigui restano esclusi.
L'allowlist comprende i nove brand nominati esplicitamente nei documenti:
Fragrance World, Paris Corner, Maison Asrar, Gulf Orchid, Arabiyat Prestige,
French Avenue, Khadlaj, Afnan e Rayhaan. Non esiste qui una lista verificata
di tredici brand. In particolare, senza `product_type` esplicito una riga
Perfumemarket viene rifiutata; uno SKU non diventa automaticamente GTIN.

## Diagnosi matching (14 Dec 2026)

`backend/scripts/catalog_arab_public_diagnosis.py` scarica i cataloghi
pubblici sequenzialmente (massimo 20 pagine, almeno 2 s tra GET), usa i
parser dei connettori e confronta l'espansione esatta precedente con la
normalizzazione canonica condivisa. Non legge né scrive il database.
Eseguire da root con:

```sh
PYTHONPATH=backend python backend/scripts/catalog_arab_public_diagnosis.py \
  --out /tmp/catalog-arab-public-diagnosis.json
```

Il report confronta baseline e codice aggiornato per retailer e in
aggregato. L'attribuzione aggregata assegna ogni identità corroborata a
ciascun retailer che l'ha proposta, invece di trattare i dry-run isolati come
contributi Tier A indipendenti. `truncated_over_cap` segnala le varianti
Tier A escluse dal batch e `complete`/`stop_reason` distingue un catalogo
Shopify completo da un fetch fermato al limite di pagine.

Il workflow manuale
`.github/workflows/catalog-matching-diagnosis.yml` produce anche il report
staged/ledger, conserva tutti e nove gli esempi Perfumemarket per il motivo
`canonical_product_has_no_declared_variants` e li confronta con le varianti
Shopify tramite URL canonico esatto o titolo esatto. L'evidenza pubblica
riporta le varianti, taglie, concentrazioni e GTIN osservati; un mancato
riscontro non viene trasformato in una corrispondenza fuzzy.

Il grouping precedente non riconosceva alias di brand già supportati dal
resolver comune (per esempio `Christian Dior`/`Dior`) e non includeva i
flag di formato nella chiave d'identità. La chiave ora usa le normalizzazioni
canoniche esatte e conserva concentrazione, formato e taglia; non usa
similarità fuzzy. Confezioni multiple, tester, refill, gift set e mini non
vengono collassati su una bottiglia standard. La regola Tier A (GTIN GS1
valido oppure identità completa corroborata da due retailer) non cambia.

La diagnosi live del 14 Dec riporta 9 Perfumemarket in
`canonical_product_has_no_declared_variants`. Questo esito si produce dopo
aver trovato il prodotto canonico, quando `canonical_matcher.py` vede
`product.variants` vuoto; `rescue_pass.py` può proporre solo identità con
variante unica e il callback finale riutilizza il matcher canonico, quindi
nessuno dei due percorsi dichiara varianti o aggira il gate. Il loader
`merge_supplemental_catalog` carica soltanto supplementi di varianti
esplicitamente verificati (Azzaro, Bplatz e Notino). Questi 9 casi sono
pertanto un gap di dati, non una promozione da correggere: senza le righe
pending con URL e prova pubblica di taglia/concentrazione non è sicuro
aggiungere una variante, e non viene creato alcun supplemento Perfumemarket.
