# Fase 3/4 — Orioudh, Parfumcity, Perfumemarket (staging, NON attivo)

Obiettivo: 6/9 retailer attivi, zero attivazioni senza prova live.
Connettori legacy già esistono nel repo (`scrapers.orioudh/parfumcity/perfumemarket`,
adapter `legacy_scrapers.py` con host allowlist e variant Shopify per
Orioudh/Parfumcity): qui si aggiunge solo il registro/gate di attivazione.

## Gate per retailer (tutti obbligatori, uno a uno)
1. Via autorizzata: feed/API se esiste (Fase 3 Awin/CJ), altrimenti scraping
   rispettoso documentato (robots/termini controllati con data, rate ≥2s,
   cooldown blocco 6h, mai bypass protezioni/anti-bot).
2. Prova live: Liquid Brun + campione varianti, offerte fresche <24h,
   EUR esplicito, concentrazione/formato corretti, GTIN solo esplicito valido.
   - Perfumemarket: 30,99 € visto 2026-12-11 store inattivo = da ri-verificare.
   - Orioudh: conflitto InStock/Sold Out noto = disponibilità ambigua, non pubblicare.
3. Censimento spedizioni (`config/shipping_census_fase3_4.json`): oggi
   TUTTE non verificate per LU/BE/FR/DE/IT/NL. Servono pagina ufficiale/
   screenshot Piero con costo, soglia gratis, tempi, resi, data. Finché
   mancano: "spedizione non verificata", totale null, mai inventato.
4. Diagnosi: stato connettore/ultimo run visibile; automazione include il
   retailer solo dopo attivazione store.

## Uscita
6/9 attivi con offerte fresche; ogni connettore in diagnosi; spedizioni
verificate o dichiarate non verificate. Costo invariato.
