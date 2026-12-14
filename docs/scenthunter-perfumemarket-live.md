# Perfumemarket Shopify live: solo Perfume, GTIN-first

## Evidenza (13 Dec 2026, 1 richiesta pagina 1)
- 250 prodotti, solo 20 `product_type=Perfume`; resto skincare/
  haircare/body. Senza filtro esatto inquina il catalogo: qui
  `Perfume` esatto, case-sensitive, tutto il resto rifiutato con
  motivo contato.
- Liquid Brun gia' in pagina 1: 30,99 EUR disponibile.
- SKU = GTIN provato: pagina prodotto dichiara UPC
  6290360375694 == sku JSON, prezzo/disponibilita' coerenti;
  250/250 SKU pagina 1 GS1-validi. GTIN da SKU solo con
  `StoreEvidence.sku_is_gtin_sample` datata (<30 giorni) e
  check digit GS1 valido; SKU invalido = proposta senza GTIN,
  mai GTIN presunto. GTIN duplicato = rifiuto.
- Valuta: products.json senza currency; EUR solo da evidenza
  datata con campione prezzo coincidente.
- Spedizione: FR gratis >100 EUR dichiarata; altri paesi non
  censiti = totale null, mai inventato.

## Matching GTIN-first
1. GTIN esatto in catalogo -> match `gtin` (stessa variante,
   anche cross-retailer: aiuta seed candidati Orioudh).
2. Fallback identita' esplicita (vendor/titolo/concentrazione/
   formato) solo se GTIN assente o fuori catalogo.
3. Non-match con motivo esatto (`gtin_not_in_catalog` /
   `identity_not_in_catalog`) per coda seed controllata.
Gate identita' invariati: concentrazione e formato ml univoci,
prezzo EUR >0, disponibilita' bool, variant id numerico.

## Baseline e verifica post-merge
Baseline riferita dal proprietario, 14 Dec 2026 circa 18:10 CET:
1.474 prodotti, 633 varianti, 5 store attivi, 246 offerte
(`deloox:23`, `easycosmetic:73`, `orioudh:71`, `parfumzentrum:42`,
`sabina:37`), 181 offerte attive non pubblicabili e 3.241 staged
irrisolte; Perfumemarket assente. Diagnosi #6: `http_429`, 2 errori
consecutivi, ultimo successo 07:02:31 UTC, non quarantinato nel report;
Shopify `too_soon_1x_day`, 0 proposte e 0 promosse.

Dopo check verdi, merge e deploy entro 5 minuti, eseguire
`Catalog Tier A offer readiness (read-only)` con `cap=200`, verificare
health, conteggi, ledger e blocchi, poi `/api/catalog/status`. Non è
disponibile apply: le proposte Shopify non abbinate non sono archiviate
con prezzo e timestamp verificabili. Attendere il ciclo consentito e
riuscito; rieseguire report e controllare i numeri live.

Il report indica `shopify_next_fetch_not_before` come massimo tra
ultimo fetch +20 ore e cooldown Shopify, quando disponibili. Non prova
la scadenza del cooldown del connettore legacy; un 429 non va riprovato
finché non è trascorso il backoff applicabile. Health non pulita blocca
le promozioni Shopify Perfumemarket anche se lo store è `active`;
un successo effettivo del connettore può ripulire la health. Per una
quarantena persistente usare solo il ripristino esplicito dopo la
finestra sicura, mai retry ripetuti. Il workflow `Catalog matching
diagnosis (read-only)` include anche fetch pubblici: non lanciarlo
durante il 429. Il nuovo report non contatta i retailer.

La diagnosi DB e l'API leggono lo stesso campo `Store.status` per gli
store attivi: la discrepanza tra osservazioni non simultanee non prova
da sola se sia cambiato lo stato o il database. Confrontare gli snapshot.

### Storico precedente

Aggiornamento 14 Dec 2026: diagnosi #5 ha individuato
`quarantined_at=2026-12-14T10:25:39Z`, `http_status=429`, 5 errori
consecutivi e ultimo successo 07:02 UTC. Il workflow Activate run #6
con `clear_quarantine=true` è riuscito dopo il probe. Live: 6 store
attivi, 310 offerte pubblicate, 68 Perfumemarket, 1.403 prodotti e
548 varianti. Il seed dry-run run #2 non ha prodotto aggiunte né
scritture; lo staging è distinto dalle proposte pubbliche complete della
diagnosi (1.172 Orioudh e 1.134 Perfumemarket).

Baseline riferita al 14 Dec 2026 circa 15:21 CET: 1.403 prodotti,
548 varianti, 5 store attivi, 236 offerte (`deloox:23`,
`easycosmetic:69`, `orioudh:71`, `parfumzentrum:40`, `sabina:33`);
Perfumemarket non compare in store attivi né `offers_by_store`.
Diagnosi read-only run #2 (13:06 UTC): 3.077 pending, inclusi 9
Perfumemarket con `canonical_product_has_no_declared_variants`.
Ultimo ledger Shopify Perfumemarket alle 12:17 UTC: 0 proposte,
0 promosse, `too_soon_1x_day`, `complete=false`.

Esiti dopo il deploy #2668: attivazione run #5 rifiutata per marker di
quarantena; diagnosi read-only run #4 (14:59 UTC) riporta Perfumemarket
`quarantined`, 9 pending, ultimo ledger Shopify 14:37 UTC
`too_soon_1x_day`, 0 proposte e 0 promosse, `complete=false`.
Il fetch pubblico della diagnosi ha risposto con 1.653 prodotti e 1.134
proposte, ma non prova da solo il motivo storico della quarantena.
Seed Tier A dry-run run #1 fallito senza scritture sul controllo
read-only del ramo PostgreSQL.

Sequenza storica della PR #1231: dopo check verdi,
merge e deploy entro 5 minuti; workflow manuale `Catalog Tier A seed`
con `apply=false` e `cap=200`. Verificare raccolte pubbliche complete
per entrambi i retailer e aggiunte >0; se non accade, fermarsi e
indagare. Dopo revisione di aggiunte, review e rifiuti, eseguire
`apply=true` e `cap=200`, che raccoglie nuovamente le fonti e rifiuta
apply se incomplete; infine workflow
`Catalog matching diagnosis (read-only)` e `/api/catalog/status`.
Verificare `stores`, ledger per retailer, presenza di Perfumemarket in
`offers_by_store` e numeri live. Gli esiti reali sono riportati sopra.
Il ripristino esplicito registra operatore, motivo e health
precedente nel ledger, solo dopo probe riuscito. La verifica finale usa
`--verify` read-only.
Il seed di deploy non modifica lo stato Perfumemarket: una riga attiva
persiste nel DB attraverso i restart, salvo quarantena o intervento
esplicito. La chiave
`offers_by_store` può avere valore zero: controllare anche il prossimo
ciclo e i motivi del ledger.

Fetch 1x/giorno, delay >=2s, UA identificabile, 403/429/5xx stop +
cooldown 6h, mai bypass. Catalogo incompleto: mai inferire cancellazioni
dai mancanti. Spedizioni non censite restano non dichiarate.

## File staging (path repo = path sotto perfumemarket-live/)
- backend/app/connectors/perfumemarket_shopify.py (nuovo)
- backend/scripts/perfumemarket_shopify.py (CLI dry-run)
- backend/tests/test_perfumemarket_shopify.py
- config/perfumemarket_shopify.example.json (enabled:false)
- docs/scenthunter-perfumemarket-live.md
Verificare __init__.py gia' in repo; import duale app/backend.app
da allineare a produzione (lezione PR #1200) prima del merge.
