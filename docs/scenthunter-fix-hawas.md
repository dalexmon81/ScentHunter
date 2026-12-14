# Fix Hawas + dedupe — diagnosi 13 dic 2026 ~03:48 CET

## Live verificato (API pubblica)
- Hawas Kobra: count 0, offer_count 0. Scaduta 01:46 CET (captured
  12 dic 00:46 UTC, Parfumzentrum 24,06 €, unica offerta).
- Liquid Brun: 3 offerte; Sabina captured 12 dic 03:52 UTC scade
  04:52 CET 13 dic, non rinnovata nonostante Sabina attiva 02:31 UTC.
- Azzaro The Most Wanted: 3 prodotti / 12 offerte (era 23 alle 20:58).
- Dior Sauvage: 4 / 9.
- Duplicati visibili: Sabina Azzaro EDT 50ml /es/ 47,45 (02:31 UTC)
  + /it/ 49,35 (11:26 UTC), stesso id retailer 22609, stessa variante;
  Easycosmetic Dior EDT 60ml ?variant=34902 + senza variant, stesso
  prezzo, captured a 11s di distanza.

## Perché refresh-first non ha rinnovato Hawas (codice, non sfortuna)
Refresh-first live ~22:07 CET; Hawas aveva 3h39m di margine (urgent).
Difetti che insieme la condannano:
1. Ordine round-robin tra retailer + deadline esecuzione 4 min
   (max_minutes/2): la coda urgent veniva tentata sempre dalla testa;
   fetch lenti/falliti consumavano la deadline, la coda (Hawas,
   scadenza più tarda tra le urgent) non veniva mai tentata.
2. Nessun tracking tentativi per URL: stessa testa ritentata ogni
   ciclo, anche se il fetch non promuoveva (pending) — head-of-line
   blocking permanente.
3. Dopo un "blocked" il loop continuava a fetchare lo stesso retailer
   nello stesso ciclo: martellamento che prolunga il blocco, poi
   cooldown store 6h = Hawas morta comunque. (Coerente con
   Parfumzentrum fermo dopo Liquid Brun 19:36 CET nei campioni;
   conferma definitiva solo dal ledger cycle.refresh/cooldowns.)
4. Nessuna priorità alle offerte uniche: perdere Hawas = perdere la
   variante e il gate deploy step 15, trattata come una delle tante.

## Fix in staging (test 8/8)
- plan_refresh: EDF rigido per bucket, sole_offer prima; backoff
  per-URL 45 min (override ultima ora prima di scadenza).
- automation: stop fetch retailer dopo blocked nel ciclo; tentativi
  persistiti in automation_state.refresh_attempts (prune 2h).
- _expiring_offers: sole_offer da conteggio reale offerte attive
  per variante sui 3 retailer fissi.
- offer_dedupe: una offerta per (store, variante); vince fresca,
  poi URL con variant esplicito, poi prezzo; canonical_url toglie
  www/locale/tracking, tiene variant=. Da applicare in search API
  (presentazione) e usare canonical_url come chiave ingestion.

## Recupero immediato (parent/browser, non fatto qui)
1. Ledger: cycle.refresh counts/outcomes + retailer_cooldowns per
   confermare cooldown Parfumzentrum vs starvation.
2. Fetch mirato Hawas Kobra Parfumzentrum (URL nota dal DB) appena
   retailer non in cooldown; mai bypass se bloccato.
3. Upload fix + dedupe in search; deploy gate step 15 torna verde
   solo con Hawas fresca.
Gate 24h invariato, nessuna offerta inventata.
