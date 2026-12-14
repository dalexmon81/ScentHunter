# Selettore Paese ScentHunter (Fase 1/7 anticipata)

Paesi: LU, BE, FR, DE, IT, NL. Default LU.

## Comportamento
- Prima visita: rilevamento approssimativo (header geo CDN lato server,
  regione di `navigator.language`/`Accept-Language` lato client).
- Scelta utente salvata sul dispositivo (`localStorage scenthunter_country`),
  sempre prioritaria sul rilevamento.
- Selettore visibile in alto (bandiera + nome), cambio = ricerca rilanciata
  con `?country=XX`.
- Backend: `search_catalog(..., destination_country=XX)` valida il Paese
  (`normalize_country`, input libero mai fidato), ricalcola
  prezzo+spedizione per offerta e ordina per totale reale crescente
  dentro ogni formato.
- Spedizione non verificata per retailer+Paese: `total_price=null`,
  etichetta "spedizione non verificata", offerta in coda. Mai inventata.

## Integrazione API (da collegare nella route esistente)
La route di ricerca deve passare il Paese scelto:
`country = normalize_country(request.args.get("country"))` oppure, senza
parametro, `detect_country(request.headers)`, poi
`search_catalog(session, q, destination_country=country)`.
La risposta include `destination_country`.

## Integrazione frontend
Includere `frontend/country-selector.js`, montare il selettore in header:
`ScentHunterCountry.init(el, code => relaunchSearch())` e costruire le
chiamate ricerca con `ScentHunterCountry.withCountry(url)`.
Mostrare il totale con `ScentHunterCountry.totalLabel(offer)`.

## Spedizioni verificate aggiunte
Parfumzentrum NL 12,20 € sotto 99 €, gratis ≥99 € (screenshot Piero
2026-12-12). Ora Parfumzentrum completa per LU/BE/FR/DE/IT/NL.
