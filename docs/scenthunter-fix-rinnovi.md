# Fix rinnovi — offerte che scadono più veloci dei rinnovi (12 dic 2026 sera)

Sintomo: pubblicate 118 → 79 in ~3h, copertura 54/548 → 50/548,
Easycosmetic fermo 18:37, Sabina 18:14 CET, Parfumzentrum si muoveva
ancora (21:14). Hawas Kobra in scadenza 01:46.

## Diagnosi (nel codice, non ipotesi)

1. **L'automazione non rinnovava mai.** Il ciclo alternava solo
   fill-holes/discovery (nuova copertura) e `run_batch` salta perfino
   gli URL freschi. Il rinnovo era delegato a un percorso separato
   (coda: job ogni 30 min per offerte >12h, limite 50) in competizione
   per lo stesso worker singolo, gli stessi retailer e la stessa
   macchina 1GB. L'espansione cannibalizzava la manutenzione: ogni
   offerta promossa oggi è un debito di rinnovo domani.
2. **Bug cooldown di massa.** Un retailer bloccato metteva in cooldown
   6h *tutti* i retailer target del ciclo
   (`if outcome["blocked"]: for target in targets: cooldown...`).
   Un solo blocco poteva silenziare Sabina+Parfumzentrum+Easycosmetic
   insieme per 6h — coerente con due retailer congelati da ~18:15-18:40
   mentre Parfumzentrum si muoveva via coda refresh separata.
3. **Filtro cooldown dopo il chunk**: un chunk di target in cooldown
   sprecava l'intero ciclo e il cursore avanzava comunque oltre.
4. **Rinnovo da età 12h = debito doppio**: 2 fetch/giorno/offerta
   (236/giorno a 118 offerte) per restare freschi in continuo.

Il throughput grezzo NON era il collo: 118 offerte richiedono
~5,9 rinnovi riusciti/ora (due a 20h, margine 4h) = ~2 per ciclo.
Era un difetto di scheduling/priorità, non di capacità.

## Fix (refresh-first)

- Ogni ciclo, **prima** della discovery: rinnovi ordinati per scadenza
  (urgenti <4h → due ≥20h → scadute da recuperare), scadenza più
  vicina prima, round-robin tra retailer (il backlog di uno non
  affama gli altri).
- Throughput sicuro per retailer: cap duri clampati 40/ciclo,
  16/retailer/ciclo, 2s tra fetch, retailer bloccato riposa 6h,
  mai bypass, mai retry a raffica.
- Discovery solo col budget fetch residuo; **in pausa** finché restano
  urgenti non drenate. Proteggere il pubblicato batte aggiungere debito.
- Cooldown **solo** per il retailer che ha davvero bloccato
  (`blocked:<slug>` da `run_batch`); blocco legacy senza slug =
  nessun cooldown (fail-safe, mai indovinare).
- Filtro cooldown **prima** del chunk; cursore sulla lista eleggibile.
- `throughput_report`: sostenibilità con numeri (richiesti/ora vs
  capacità, max offerte sostenibili). Capacità da cap è un limite
  superiore: sostituire success_rate/cicli-ora con i valori reali del
  ledger `refresh.outcomes` dopo 48h.
- `diagnose_stall`: flag nominati (stale_store, multi_store_cooldown,
  no_recent_cycle, memory_skips) invece di decadimento silenzioso.
- Gate freschezza 24h **mai toccato**; rinnovo via legacy fetch e
  gate di matching/promozione esistenti; niente prezzi inventati.
- Kill switch `SCENTHUNTER_REFRESH_FIRST_ENABLED=0`.

## File (path repo = path sotto `fix-rinnovi/`)

- `backend/app/workers/refresh_first.py` (nuovo, logica pura)
- `backend/app/workers/automation.py` (base fase1-worker + refresh-first,
  cooldown solo-bloccato, filtro prima del chunk; verificare diff vs main)
- `backend/scripts/coverage_discovery_batch.py` (base fase1-hooks + hook
  `_expiring_offers`/`_refresh_offer` + outcome `blocked:<slug>`;
  verificare diff vs main, trapiantare solo le aggiunte se main è avanzato)
- `backend/tests/test_refresh_first.py` (12 test)
- `docs/scenthunter-fix-rinnovi.md`

## Verifica attesa dopo merge

Ledger `cycle.refresh`: counts urgent/due/expired, outcomes per ciclo,
allocation/discovery_paused. Successo = urgenti drenate ogni ciclo,
pubblicate stabili o in crescita per 48h, nessun retailer stale >2h
senza flag spiegato. Se outcomes mostrano molti `pending`/errori di
matching sul rinnovo, il collo è identità, non scheduling: dirlo coi
numeri, non abbassare i gate.
