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

Operazioni da eseguire **dopo** questa PR, non ancora effettuate:

1. Attendere check verdi, fare merge e deploy entro 5 minuti.
2. Esaminare connector health nella diagnosi; eseguire il workflow manuale
   `Activate Shopify Perfumemarket` con `clear_quarantine=true`. Il
   ripristino richiede un nuovo fetch pubblico Shopify riuscito e viene
   registrato nel ledger. Se il probe fallisce, fermarsi.
3. Eseguire il workflow manuale `Catalog Tier A seed` su `main` con
   `apply=false`, `cap=200`; esaminare aggiunte, revisione e rifiuti.
4. Solo dopo verifica del dry-run, eseguire lo stesso workflow con
   `apply=true`, `cap=200`. Il cap vale per le varianti; il seed non
   crea offerte e non pubblica le proposte. Rivedere counts e ledger.
5. Eseguire `Catalog matching diagnosis (read-only)` e verificare
   `stores`, ledger per retailer e pending; poi controllare
   `/api/catalog/status`, inclusa la presenza di `perfumemarket` in
   `offers_by_store` e i numeri live.
6. La chiave
   `offers_by_store` può indicare zero offerte: controllare il valore,
   il prossimo ciclo Shopify, il limite giornaliero e i motivi nel ledger.
   Tier B resta in revisione fino a evidenza sufficiente.

Il seed accetta solo evidenza presente nello staging: dati mancanti o
ambigui restano esclusi, anche se il dry-run non produce aggiunte.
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
