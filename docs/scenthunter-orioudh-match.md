# Orioudh matching: diagnosi 1/1172 e fix

## Numeri veri (13 Dec 2026)
- Dry-run completo Orioudh: 1.257 prodotti, 1.172 proposte valide.
- Produzione dopo attivazione: 1 promossa (Liquid Brun 31,85 EUR).
- Campione pagina 1 (250 prodotti, 1 richiesta) contro catalogo
  centrale locale (61 brand, 1.389 prodotti, 516 varianti, solo
  328 prodotti con varianti; clone locale, produzione 548 varianti):
  - 158/250 vendor fuori catalogo (Fragrance World 73 in pagina 1,
    Paris Corner, Maison Asrar, Gulf Orchid, Arabiyat Prestige,
    Khadlaj parzialmente...);
  - 92/250 vendor in catalogo; 61 fragranza fuori catalogo;
  - 29/250 fragranza esatta; 13 senza variante in catalogo;
    16 con formato corrispondente.
- Conclusione: il collo principale e' il catalogo centrale
  piccolo/designer contro assortimento arabo/nicchia Orioudh.
  Nessun fix di parsing promuove cio' che il catalogo non contiene:
  serve espansione catalogo controllata dai candidati (sotto),
  non abbassare i gate.

## Perdite di parsing corrette qui
- Titoli "X by Brand - Men Perfume - EDP - 100 ml": fragranza
  pulita esplicita nel record (prima derivata dal titolo sporco).
- "Elaf Fleur Eau de Parfum 100ml by Arabiyat Prestige": suffissi
  concentrazione/formato rimossi.
- Typo retailer "Extract de parfum" / "Extrait de Perfume":
  Extrait, non Parfum generico (mismatch vero vs catalogo EDP
  resta rifiutato, es. Spirito Mystic).
- Promozione non piu' silenziosa: Counter motivi esatti
  (store_not_active, canonical reason, normalize failed...).
  Prima: bool, impossibile distinguere le cause dai ledger.

## Espansione catalogo (prossimo passo reale)
`catalog_candidates` raggruppa i non-match con identita' esplicita
(brand/fragranza/concentrazione/formato) in coda seed controllata.
Ordine consigliato:
1. seed candidati con count>=2 o conferma secondo retailer
   (Perfumemarket GTIN aiuta: stesso GTIN = stessa variante);
2. brand arabi nuovi (Fragrance World, Paris Corner, Maison
   Asrar, Gulf Orchid, Arabiyat Prestige) solo con identita'
   esplicita unica, mai duplicati (chiave normalizzata);
3. varianti mancanti per prodotti gia' in catalogo
   (13/29 nel campione: Rayhaan/Afnan senza variante).
Mai creazione automatica non revisionata in questo staging.

## Perfumemarket Shopify (valutazione parallela)
- Pagina 1 reale: 250 prodotti, solo 20 tipo Perfume (resto
  skincare/haircare/body: La Roche-Posay, CeraVe, Vichy...).
  Senza filtro product_type=Perfume inquina il catalogo.
- Liquid Brun presente gia' in pagina 1: 30,99 EUR disponibile.
- SKU = GTIN: 250/250 SKU pagina 1 GS1-validi; pagina prodotto
  Liquid Brun dichiara UPC 6290360375694 == sku JSON, prezzo
  30,99 EUR InStock coerente. GTIN-first possibile con evidenza
  store datata (UPC esplicito), mai SKU presunto senza prova.
- Titoli formato prefisso brand ("French Avenue Liquid Brun
  100ml EDP - Men"): extractor gestisce anche questo formato.
- Spedizione: Francia gratis sopra 100 EUR dichiarata in pagina;
  altri paesi non censiti = totale null, mai inventato.
- Verdetto: attivare dopo Orioudh, solo Perfume, GTIN-first;
  atteso match migliore (designer + arabi con GTIN), volume
  fragranze minore per pagina.

## File staging (path repo = path sotto orioudh-match/)
- backend/app/catalog/orioudh_match.py (nuovo, logica pura)
- backend/app/workers/shopify_promote.py (base shopify-activate
  + fragranza pulita, concentrazione typo, Counter motivi;
  verificare diff vs main prima upload, produzione puo' differire
  es. shopify_persistence PR #1200)
- backend/tests/test_orioudh_match.py (16 test)
- docs/scenthunter-orioudh-match.md
Verificare __init__.py gia' in repo prima di caricarli.
