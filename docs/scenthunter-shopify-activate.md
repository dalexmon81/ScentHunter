# Shopify Orioudh — fix Oils + promozione nel worker (13 Dec 2026)

Dry-run paginazione completa: **1172 proposte**, Liquid Brun **31,85 €**
disponibile identità esatta. Due cose mancavano per attivare:

1. **Fix filtro Oils**: `product_type="Perfume Oils"` trapelava perché
   il deny matchava solo `\boil\b` singolare e l'allow matchava
   "perfume". Ora deny copre `oils?`/`attar` e vince sempre; titolo
   con "perfume oil/fragrance oil/essential oil/attar/olio profumato"
   escluso anche se il tipo è Unisex. Dopo il fix le proposte saranno
   meno di 1172 (oli fuori): è il comportamento voluto.
2. **Promozione iniettata**: `shopify_promote.make_promote` è l'unico
   write path, fail-closed per proposta (store orioudh active,
   evidenza <24h, EUR esplicito >0, disponibilità bool, URL host
   allowlist + variant coerente, canonical matcher risolve la
   variante, normalize/record_match/promote_offer esistenti).
   Nessun match = nessuna promozione, mai variante creata qui.
   GTIN mai da SKU/titolo. Spedizione non censita = totale null.

## Integrazione automazione
`automation._run_shopify` gira a ogni ciclo ma agisce 1x/giorno
(≥20h, stato `shopify_orioudh_state` in automation_state, ledger
sotto `shopify`). Fetch reale: 1 GET/pagina products.json, UA
identificabile, delay ≥2s, nessun retry; 403/429/5xx = stop +
cooldown 6h, mai bypass. Errori mai nel ciclo principale.

## Attivazione (passi separati, in ordine)
1. Merge PR (default spento: `SCENTHUNTER_SHOPIFY_ENABLED` assente/0).
2. Store `orioudh` active in DB (decisione attivazione retailer).
3. `SCENTHUNTER_SHOPIFY_ENABLED=1` su Fly.
4. Primo ledger `shopify`: proposte/promoted/rejected reali; Liquid
   Brun Orioudh 31,85 € deve comparire se matcher risolve.
Scadenze oneste: evidenza valuta 30 giorni e robots/termini 90 giorni
dal 13 Dec 2026, poi skipped finché non ricontrollati e aggiornati
in `automation.SHOPIFY_CHECKED_AT`.
