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

Da eseguire dopo i check verdi: merge, deploy entro 5 minuti; verificare
connector health nella diagnosi, poi workflow manuale
`Activate Shopify Perfumemarket` con `clear_quarantine=true`; se il
nuovo probe pubblico fallisce, fermarsi. Proseguire con
workflow manuale `Catalog Tier A seed` con `apply=false` e `cap=200`,
revisione risultati, quindi `apply=true` e `cap=200`; infine workflow
`Catalog matching diagnosis (read-only)` e `/api/catalog/status`.
Verificare `stores`, ledger per retailer, presenza di Perfumemarket in
`offers_by_store` e numeri live. Questi passi non sono ancora stati
eseguiti. Il ripristino esplicito registra operatore, motivo e health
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
