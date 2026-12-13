# Piano B Shopify products.json — verifica 2026-12-13

## Evidenza robots/termini (controllati 2026-12-13 ~03:55 CET)

| Retailer | robots.txt | Termini | Divieto automatizzato |
|---|---|---|---|
| Orioudh (orioudh.com) | Shopify, `User-agent: * Allow: /`, nessun Disallow su /products.json | /pages/terms-and-conditions, solo vendita | nessuno trovato |
| Parfumcity (www.parfumcity.nl) | idem | /policies/terms-of-service, breve, solo ordini/prezzi | nessuno trovato |
| Bplatz (bplatz.de) | idem | /pages/geschaftsbedingungen, AGB vendita | nessuno trovato |
| Perfumemarket (perfumemarket.eu) | idem (Shopify confermato) | /policies/terms-of-service, vendita consumatori | nessuno trovato |

Conclusione: nessuna evidenza di divieto per una lettura 1x/giorno di
/products.json con User-Agent identificabile. NON è un feed concesso:
attivazione per-retailer solo dopo ricontrollo datato robots/termini,
validazione campione prezzo/disponibilità vs pagina prodotto, valuta EUR
esplicita verificata (products.json non dichiara valuta), spedizioni
censite o dichiarate non verificate (totale null). Bplatz resta arabi-only
e in quarantena fino a prova live. 403/429/5xx = stop + cooldown 6h, mai bypass.

## Connettore (staging, enabled:false, propose-only)
- Piano clampato: max 20 pagine x 250, delay >=2s, intervallo >=20h.
- Gate identità: vendor/titolo/handle, concentrazione e formato ml espliciti
  e univoci, prezzo EUR esplicito >0, available bool, variant id numerico,
  dedupe per variant id, host allowlist. GTIN mai da SKU/titolo (assente in
  products.json): matching per identità, promozione solo via gate esistenti.
- Disponibilità Orioudh: conflitto noto InStock/Sold Out va validato su
  campione prima di fidarsi del flag.
