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

## Sequenza reale

1. Upload PR, check verdi, merge, deploy ≤5 min.
2. Dry-run CLI su proposte reali Orioudh+Perfumemarket complete:
   conteggi Tier A / revisione / rifiuti con motivi.
3. Seed supplementale Tier A, verifica ledger promozione ciclo
   successivo (attese più promozioni Orioudh/Perfumemarket).
4. Coda revisione: secondo retailer o revisione umana registrata
   prima di qualsiasi seed Tier B. Mai creazione automatica.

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
