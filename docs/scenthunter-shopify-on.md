# Attivazione Shopify Orioudh (Piano B)

Prerequisiti già mergiati: connettore Shopify (PR #1194), worker
giornaliero (#1195), promozione fail-closed (#1196, default spento).
Dry-run 2026-12-13: 1.257 prodotti, 1.172 proposte, Liquid Brun
31,85 EUR disponibile.

## Sequenza (workflow `shopify-orioudh-on`, dispatch manuale)
1. `scripts/activate_orioudh.py` via SSH sulla macchina app:
   store `orioudh` creato active se manca, no-op se active,
   **rifiuto** se quarantined/inactive senza input
   `confirm_reactivate=true` (guardia anti-riattivazione intatta).
2. `flyctl secrets set SCENTHUNTER_SHOPIFY_ENABLED=1` (senza
   `--stage`): Fly riavvia le macchine, il worker riparte col flag,
   il primo ciclo automazione fa il fetch giornaliero Orioudh e
   promuove solo via gate (matcher indipendente, EUR esplicito da
   evidenza valuta-store, spedizione non censita = totale null).

## Verifica dopo l'attivazione
- Ledger automazione `shopify`: proposte/promoted/rejected reali.
- Ricerca Liquid Brun: offerta Orioudh 31,85 EUR attesa se il
  matcher risolve la variante (nessuna promozione inventata).
- Job workflow timeout 5 minuti (regola Piero); il riavvio Fly
  può proseguire oltre il job.

## Kill switch
`flyctl secrets unset SCENTHUNTER_SHOPIFY_ENABLED --app scenthunter`
(o `=0`): worker Shopify spento al riavvio, offerte già promosse
scadono da sole a 24h senza rinnovo.
