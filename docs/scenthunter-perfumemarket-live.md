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

## Attivazione (in ordine, niente automatico qui)
Merge -> store active guarded -> env enabled su Fly -> primo
ledger reale (pagine/proposte/rifiuti/match) -> spedizioni
censite. Fetch 1x/giorno, delay >=2s, UA identificabile,
403/429/5xx stop + cooldown 6h, mai bypass. Catalogo
incompleto: mai inferire cancellazioni dai mancanti.
Deploy: regola 5 minuti.

## File staging (path repo = path sotto perfumemarket-live/)
- backend/app/connectors/perfumemarket_shopify.py (nuovo)
- backend/scripts/perfumemarket_shopify.py (CLI dry-run)
- backend/tests/test_perfumemarket_shopify.py
- config/perfumemarket_shopify.example.json (enabled:false)
- docs/scenthunter-perfumemarket-live.md
Verificare __init__.py gia' in repo; import duale app/backend.app
da allineare a produzione (lezione PR #1200) prima del merge.
