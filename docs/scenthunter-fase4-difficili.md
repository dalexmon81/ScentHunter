# Fase 4 — Retailer difficili (preparazione, non attivi)

Planning reale Fase 0–11, Fase 4: Notino via API.SH (termini scritti),
Bplatz solo arabi con prova live, Deloox via feed/accordo (mai bypass
anti-bot). Uscita: 9/9 retailer attivi. Stato reale: siamo a Fase 0/1
(copertura 54/548); questo staging è solo preparazione in parallelo,
nessun retailer attivato e Fase 4 non è raggiunta.

## Gate per retailer
- **Notino**: unica via API.SH dopo conferma termini per iscritto
  (data registrata); freschezza `provider_fetched_at` <12 h; un record
  API.SH non porta mai `source_updated_at` (se presente, evidenza
  rifiutata); scraping rifiutato per costruzione.
- **Bplatz**: vende solo profumi arabi (non Dior): allowlist brand
  arabi in codice, brand designer = rifiuto (zero falsi match);
  riattivazione solo dopo prova live del fallback first-party con
  campione arabo verificato.
- **Deloox**: protezione anti-bot, mai bypass (flag esplicito nei gate);
  unica via feed affiliato, accordo diretto o API autorizzata con
  riferimento accordo registrato; scraping sempre rifiutato. Se nessuna
  via autorizzata, resta fuori con esito documentato, non forzato.

## Gate comuni
Prova live ≥3 offerte distinte fresche <24 h inclusa French Avenue
Liquid Brun EDP 100 ml identità esatta, EUR esplicito, host allowlist,
disponibilità non ambigua, GTIN solo esplicito GS1-valido (la fixture
Liquid Brun non valida va scartata, mai attaccata alla variante),
robots/termini datati, spedizioni LU/BE/FR/DE/IT/NL censite da pagina
ufficiale/screenshot oppure dichiarate non verificate (totale null, mai
inventato), rate ≥2 s, 403/429 = stop + cooldown 6 h, ordinamento mai
influenzato da commissioni. Piano clampato: max 3 query / 6 pagine
(limiti duri 5/10 anche con config errata).

## Prossimo passo reale
Uno alla volta e solo quando le fasi precedenti lo consentono: Notino
richiede i termini API.SH scritti (passo esterno), Bplatz la prova live
araba, Deloox un contatto feed/accordo. Finché manca un gate, store
inattivo e nessuna offerta pubblicata.
