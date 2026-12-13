# Shopify Orioudh — preparazione finale attivazione (2026-12-13)

## Evidenza campione
- `GET https://orioudh.com/products.json?limit=250&page=1`, UA
  identificabile: HTTP 200, 250 prodotti/250 varianti, 136 disponibili,
  prezzi 6,95–141,17 (valuta non dichiarata nel JSON).
- Identità titoli: formato ml 249/250, concentrazione 233/250, entrambi
  233/250; SKU 250/250; GTIN assente (mai da SKU/titolo).
- Tipi: 99 unisex, 71 uomo, 62 donna, 13 gift set, 4 deodoranti, 1 olio.
- Validazione: Fig Cream by Gulf Orchid EDP 100 ml — JSON 38.90
  available=true = pagina 38,90 € JSON-LD EUR InStock, stesso variant/SKU.
- Liquid Brun NON in pagina 1: serve paginazione completa.

## Cosa aggiunge questa preparazione
- **Paginazione completa** sequenziale (max 20×250, delay ≥2s): stop su
  pagina corta/vuota = completa; 403/429/5xx = stop incompleto + cooldown
  6h mai bypass; tetto pieno = troncato segnalato. Dedupe variant tra
  pagine. Incompleto ⇒ mai inferire cancellazioni dai mancanti.
- **Valuta-store datata**: evidenza EUR da pagina prodotto JSON-LD con
  campione prezzo coincidente, scadenza 30 giorni; scaduta/assente ⇒
  nessun fetch. `currency_explicit` mai dal solo products.json.
- **Filtro tipi**: solo fragranze; gift set/deodoranti/oli/body/sample
  esclusi, tipo sconosciuto rifiutato (mai presunto).
- **Worker 1x/giorno** (`shopify_daily`): stato persistito
  last_fetch/cooldown, intervallo ≥20h, robots/termini datati <90 giorni,
  propose-only (senza gate promozione = dry-run con conteggi), ledger
  completo, kill switch enabled=False / SCENTHUNTER_SHOPIFY_ENABLED=0.
  Spedizione non censita ⇒ shipping/total null, mai inventato.

## Prima dell'attivazione reale (checklist in config)
1. Dry-run 1 ciclo completo e lettura ledger (pagine/proposte/rifiuti).
2. Liquid Brun presente in paginazione completa, identità esatta.
3. Spedizioni Orioudh censite (pagina ufficiale/screenshot) o dichiarate
   non verificate.
4. Gate promozione iniettato nel worker automazione.
Non è un feed concesso: robots/termini ricontrollati e datati a ogni
attivazione, frequenza 1x/giorno, UA identificabile.
