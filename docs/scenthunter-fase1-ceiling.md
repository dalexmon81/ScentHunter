# Fase 1 — tetto copertura 3 retailer e piano uscita 60%

Stato reale 12 dic 2026 sera: **54/548 fresche (9,9%)**, uscita
≥60% = **≥329, mancano 275**. Siamo a Fase 0/1.

## Il tetto oggi è ignoto — e va detto così

Con i dati aggregati disponibili (54 coperte, 78 celle buco,
pending 1.096 righe ma varianti distinte non contate, rotazione
partita 12 dic) il tetto vero sta tra **54 e 548**: nessuna misura
seria può dire oggi se 329 è raggiungibile coi soli Sabina,
Parfumzentrum, Easycosmetic. Chi afferma il contrario inventa.

Questo staging rende il tetto misurabile appena la diagnosi
esporta le celle variante×retailer (stati in
`coverage_ceiling.py`): lower bound (prova di vendita), likely
(+ pending match), upper bound (totale − assenti provate su
tutti e 3). Verdetti: `feasible_proven`, `feasible_likely`,
`unknown`, `impossible_with_3_retailers`.

## Sensibilità (numeri veri, tetto ipotetico dichiarato)

| Tetto vero | 329 fattibile? | % del tetto da catturare |
|---|---|---|
| 250 | no | 131,6% |
| 300 | no | 109,7% |
| 329 | sì, zero margine | 100% |
| 400 | sì | 82,2% |
| 450 | sì | 73,1% |
| 548 | sì | 60,0% |

Lettura: serve un tetto ≥400 per avere margine operativo; a
329–350 ogni buco catalogo/conflitto concentrazione (24) rende
l'uscita quasi impossibile senza abbassare gate — vietato.

## Scenari ritmo (ipotesi dichiarate, non promesse)

A ~600 target/giorno (automazione accelerata): hit-rate 5% →
30 nuove/giorno → ~10 giorni; 10% → 60/giorno → ~5 giorni;
20% → 120/giorno → ~3 giorni. Al netto del decadimento
freschezza 24h, che va misurato: se il refresh non tiene le
già coperte, il netto cala e i giorni si allungano.

## Piano uscita (in ordine)

1. **Completare la rotazione** finché `rotation_searched_pct`
   ≈100% sui 3 retailer: prima di allora il verdetto resta
   `unknown` per costruzione e ogni stima è fumo.
2. **Rescue pending** deduped priorità buco→zero (worker già
   mergiato): converte likely→covered senza fetch extra.
3. **Coda catalogo** 64+40 con prova retailer, una alla volta.
4. **Refresh in scadenza prima di discovery** (freschezza 24h).
5. **Diagnosi giornaliera** riporta lower/likely/upper + verdetto.
   Se `upper_bound < 329`: dirlo a Piero con numeri — Fase 1
   non chiude coi soli 3 retailer; opzioni oneste = anticipare
   Fase 3 (Perfumemarket/Parfumcity/Orioudh) o rinegoziare
   l'uscita. Mai gate abbassati, mai offerte inventate.
6. Uscita solo con ≥329 fresche verificate da diagnosi + buchi
   classificati.

## Integrazione

Export celle dalla diagnosi esistente (sola lettura) →
`backend/scripts/coverage_ceiling_report.py export.json`.
Exit code 1 solo su `impossible_with_3_retailers`, per alert
nel monitoraggio giornaliero. Test locali 9/9 verdi.
