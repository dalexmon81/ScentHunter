# Fase 1 next — perché 54/548 e come uscire

Stato reale 12 dic 2026 sera: **54/548 varianti con offerta fresca =
9,9%**. Uscita Fase 1 ≥60% = **≥329 varianti, mancano 275**.
Offerte pubblicate 117, celle buco 78. Siamo a Fase 0/1: le
preparazioni fasi successive non contano come progresso.

## Perché così bassa (in ordine di peso)

1. **Rotazione partita tardi.** Fino all'11 dic discovery = query
   manuali uguali ogni giorno, nessuna rotazione catalogo: ~510
   varianti mai cercate. Automazione Fase 0 live solo dal 12 dic
   mattina, accelerata (15 min/chunk 8) dal pomeriggio: la copertura
   sale (18 → 37 → 47 → 54 in ~24h) ma il denominatore è 548 e ogni
   offerta scade a 24h: serve ritmo sostenuto, non un blocco.
2. **Pending matching (1.096 l'11 dic sera).** `no_exact_catalog_variant`
   627 + `incomplete_retailer_facts` 302 = 85% del backlog. Per store:
   Easycosmetic 506, Parfumzentrum 292, Sabina 77 (Deloox 189 e
   Notino 32 fuori Fase 1). Cause provate: suffisso `(man)`, brand
   "Christian Dior" vs "Dior", concentrazione incorporata nel nome
   catalogo, formato solo in slug URL/titolo, concentrazione spagnola
   Sabina, `parfum spray/vapo`. Molte correzioni già mergiate
   (PR #1167/#1168, pending rescue): l'effetto si vede solo quando
   l'automazione ripassa quei pending — riprocessare senza dedupe
   spreca budget fetch.
3. **Buchi catalogo veri.** `canonical_variant_no_declared_size` 64 +
   `retailer_fragrance_not_in_catalog` 40: il retailer vende un
   formato/fragranza che il catalogo non dichiara. Non si risolve col
   matching e non si inventano varianti: coda di revisione catalogo
   con prova (pagina retailer), come Azzaro EDP 150 ml.
4. **Conflitti concentrazione 24**: fail-closed corretto, non
   correggibili in automatico (EDP Intense ≠ Parfum Intense ≠ EDT).
5. **Solo 3 retailer attivi e formati non venduti ovunque**: una
   variante conta coperta con ≥1 offerta fresca; se nessuno dei 3 la
   vende in quel formato, resta a zero finché Fase 3 non attiva
   altri retailer. Il 60% va quindi misurato anche come "% delle
   varianti che almeno un retailer attivo vende" alla diagnosi,
   altrimenti si insegue un tetto ignoto.
6. **Freschezza 24h**: copertura = fresca, non "mai vista". Refresh
   in scadenza prima della discovery nuova, sempre (scheduler già
   corretto PR #1156; fetch mirato riparato PR #1176).

## Correzioni sicure preparate (questo staging, nessun push)

`backend/app/catalog/fase1_next_matching.py` (logica pura, proposta
per `canonical_matching`, mai promozione diretta):
- Estrazione concentrazione multilingua prioritaria (EDP Intense ≠
  Parfum), spagnolo Sabina, `parfum spray/vapo`; conflitti = pending.
- Estrazione formato univoco da titolo/slug/fl oz standard; gift
  set/duo/due taglie = pending.
- Nome: prefisso brand e suffisso genere rimossi, frasi
  concentrazione fuori, "intense" resta identità.
- Guard alias esatto altra concentrazione (regressione #1167).
- Catalog gap classificato con azione coda revisione, mai auto-create.
- `triage_pending`: dedupe store+SKU/URL, priorità buco/variante a
  zero/correggibile; `coverage_math` per il report giornaliero.
- CLI `backend/scripts/fase1_coverage_triage.py` su export JSON.

Test locali: 16/16 verdi (vedi test file).

## Piano d'uscita Fase 1 (misurabile, senza inventare fasi)

1. Automazione accelerata gira 48h; diagnosi giornaliera riporta
   coperte/zero/buchi/pending per motivo. Se in 48h la salita non è
   proporzionale a ~600 target/giorno, il collo è matching/catalogo,
   non ritmo: integrare questo rescue nel worker e ripassare i
   pending deduped in priorità buco→zero.
2. Coda catalogo: lavorare i 64+40 con prova retailer, una variante
   alla volta, mai GTIN inventato.
3. Misurare il tetto reale: varianti vendute da ≥1 dei 3 attivi.
   Se tetto <329, Fase 1 non chiude coi soli 3 retailer e va detto
   a Piero con numeri prima di passare a Fase 3, non nascosto.
4. Uscita solo con ≥329 fresche + buchi classificati, verificati da
   diagnosi, non da campioni di ricerca.
