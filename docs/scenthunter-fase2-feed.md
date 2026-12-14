# Fase 2 — Feed e affiliazione (piano operativo)

Definizione Piero (12 dic 2026): publisher Awin/CJ, feed retailer,
CPA 3–8%, link dichiarati, ordinamento mai influenzato, decisione
hosting Fly vs Hetzner. **Uscita: ≥2 retailer via feed/API, costo
totale < 20 €/mese.**

Stato: staging pronto, **nessuna iscrizione/email esterna inviata**.
Le iscrizioni publisher sono azioni di Piero (account a suo nome).

## 1. Sequenza operativa

| Passo | Chi | Esito |
|---|---|---|
| 1. Account publisher Awin (profilo ScentHunter, sito scenthunter.fly.dev, descrizione comparatore profumi LU/BE/FR/DE/IT/NL) | Piero | ID publisher |
| 2. Richiesta programmi profumi su Awin (priorita': retailer DE/EU con feed CSV giornaliero, es. Parfumdreams gia' censito 5%; poi FR/IT/NL/BE) | Piero approva lista, Muse prepara testi | Approvazione per negozio |
| 3. Account publisher CJ solo se un retailer target sta solo li' (Notino CJ gia' rimosso: non riaprire senza motivo) | Piero | ID publisher |
| 4. Per ogni programma approvato: URL feed in secret/env (mai in repo), riga in config `enabled:true` | Muse | Connettore attivo |
| 5. Ingest schedulato nel worker esistente: feed ogni 12–24h, API ogni 6h; ledger righe lette/pubblicabili/rifiutate+motivi | Muse | Diagnosi automatica |
| 6. Matching GTIN-first sulle righe feed; pending raggruppati come Fase 1 | Muse | Copertura sale senza scraping |
| 7. Link affiliati dichiarati in scheda ("link affiliato") + pagina trasparenza; ordinamento per costo totale, commissione mai nel ranking (test dedicato) | Muse | Fiducia + CPA |

Candidati ordine di resa: (a) retailer gia' attivi se offrono feed
(Sabina/Parfumzentrum/Easycosmetic: chiedere, sostituisce scraping);
(b) Notino API.SH dopo conferma scritta termini (gate esistente);
(c) programmi Awin profumi DE/EU; (d) FR/IT/NL/BE su Awin/CJ.
Deloox/Bplatz: solo via autorizzata, invariato.

## 2. Connettore generico (staging)

`backend/app/connectors/feed.py`: parser CSV (delimitatori auto, prezzi
EU `33,20`), XML (Google `g:*`/RSS e piatto), JSON API (liste o
`products/items/offers/results/data`); alias campi Awin/CJ/Google/IT-DE-FR-ES-NL.

Gate identici al catalogo: external_id+titolo, prezzo EUR esplicito >0,
URL valido, disponibilita' nota, freschezza feed ≤24h / API ≤12h
(`provider_fetched_at`). GTIN solo campo esplicito GS1 valido.
Dedupe retailer+external_id (vince piu' fresca). Rifiuti con motivi
per il ledger, mai righe sparite in silenzio. `sort_offers` ordina per
totale reale (spedizione ignota = in coda), commissione esclusa per
costruzione e test.

Integrazione in produzione (quando ≥1 feed approvato): download nel
worker automazione esistente (timeout, 1 fetch per retailer per ciclo,
stop su 401/403/429 senza retry aggressivi), `ingest()` -> staging ->
matching esistente -> offerte. Nessun nuovo servizio.

## 3. Hosting: Fly vs Hetzner (decisione)

| | Fly 1GB always-on + Neon | Hetzner CX22 + Postgres locale |
|---|---|---|
| Costo | ~7 €/mese (+Neon 0–15 € se supera free) | ~4–6 €/mese tutto incluso |
| Lavoro | Zero manutenzione, deploy attuale verde | Migrazione, backup/monitoraggio nostri |
| Rischio | Quota Neon (riapre 1 gen), OOM 1GB | Singola scatola, tempo di Piero/Muse |

**Decisione: restare su Fly ora.** Costo attuale ~7 €/mese, dentro
budget, automazione appena stabilizzata: migrare ora e' il "trasloco a
vuoto" gia' scartato in ARCHITETTURA.md. Trigger di revisione (uno
basta): Fly+Neon > 15 €/mese per 2 mesi, OOM ripetuti che richiedono
2GB (~13 €), o quota Neon di nuovo esaurita a regime. A quel punto
Hetzner CX22 con backup cifrato fuori sede (workflow esistente PR #1120).

## 4. Uscita fase (misurabile)

- ≥2 retailer via feed/API con offerte pubblicabili fresche in diagnosi.
- Costo mensile totale documentato < 20 €.
- Link affiliati dichiarati live; test ordinamento-indipendente verde.
- Zero scraping nuovo per i retailer coperti da feed.
