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
  (clamp 500), ID deterministici `SH-ARAB-<gtin|hash>`, evidenza
  registrata. Nessuna offerta/prezzo: solo identità catalogo,
  promozione resta ai gate esistenti.

## Sequenza reale

1. Upload PR, check verdi, merge, deploy ≤5 min.
2. Dry-run CLI su proposte reali Orioudh+Perfumemarket complete:
   conteggi Tier A / revisione / rifiuti con motivi.
3. Seed supplementale Tier A, verifica ledger promozione ciclo
   successivo (attese più promozioni Orioudh/Perfumemarket).
4. Coda revisione: secondo retailer o revisione umana registrata
   prima di qualsiasi seed Tier B. Mai creazione automatica.
