# Fase 3 — Parfumcity / Orioudh (preparazione, non attivi)

Planning reale Fase 0–11: Fase 3 = retailer 4–6 (Perfumemarket,
Parfumcity, Orioudh), attivazione uno alla volta, via dati autorizzata,
prova live prima di pubblicare. Uscita: 6/9 retailer attivi con offerte
fresche. Questo staging prepara solo Parfumcity e Orioudh; Perfumemarket
ha il suo staging separato. Nessuno dei due è attivo.

## Gate prima di qualsiasi prova/attivazione
1. Via autorizzata dichiarata: feed, API o scraping rispettoso documentato.
2. Robots/termini verificati con data.
3. Prova live valutata da `fase3_altri_live_proof.py`: ≥3 offerte distinte
   fresche <24h inclusa French Avenue Liquid Brun EDP 100 ml identità
   esatta, EUR esplicito, host allowlist, Shopify `variant` numerico
   obbligatorio e coerente, disponibilità con segnali concordi
   (conflitto noto Orioudh InStock vs Sold Out = rifiuto), GTIN solo
   esplicito GS1-valido.
4. Spedizioni LU/BE/FR/DE/IT/NL censite da pagina ufficiale/screenshot
   oppure dichiarate non verificate: totale null, mai inventato.
5. Rate ≥2 s, 403/429 = stop + cooldown 6 h, mai bypass.

Piano clampato in codice: max 3 query / 6 pagine (limiti duri 5/10).

## Prossimo passo reale
Dichiarare via autorizzata + controllo robots/termini datato per un
retailer alla volta, eseguire la prova dal legacy connector esistente,
valutare l'evidenza JSON con la CLI, censire le spedizioni. Finché manca
uno di questi, store inattivo e nessuna offerta pubblicata.
