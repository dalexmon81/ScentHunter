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

## Audit offline alias Easycosmetic

`backend/scripts/easycosmetic_alias_audit.py` contiene un'allowlist
versionata di titoli completi, limitata a Easycosmetic e verificata contro
identità e variante uniche nel catalogo JSON locale. Il solo caso provato
è French Avenue Liquid Brun EDP 100 ml: titolo osservato nella fixture
`backend/tests/test_easycosmetic_availability.py`, prodotto `SH-0030` e
variante `VAR-f87146c82d167f4c` nel catalogo. Il matcher legacy lo risolve
già esattamente; non è un recupero aggiuntivo dimostrato.

L'audit non modifica il matcher, il database o le offerte: un eventuale
`recoverable_by_alias_review` è solo un candidato da verificare, non una
promozione. Non misura direttamente i pending Tier A nel database né
garantisce che un candidato superi il resolver canonico DB. In assenza di
evidenza completa o con identità duplicata non propone l'alias.
Titolo, marca e formato devono essere espliciti; se presente, la
concentrazione deve concordare. Campi aggiuntivi non esaminati sono
rifiutati, non ignorati.

Esempio riproducibile senza rete, usando la fixture osservata:

```sh
cat > /tmp/easycosmetic-alias-input.json <<'EOF'
[
  {
    "retailer": "easycosmetic",
    "raw_name": "French Avenue Liquid Brun Eau de Parfum Spray (100 ml)",
    "brand_raw": "French Avenue",
    "size_ml": 100,
    "concentration": "EDP"
  }
]
EOF
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend python backend/scripts/easycosmetic_alias_audit.py \
  --input /tmp/easycosmetic-alias-input.json
```

Il report separa `baseline_no_exact`, `reviewable_by_alias` e
`projected_no_exact_if_all_reviewed` (ipotesi, non risultato effettivo).
`already_exact` identifica il caso già risolto; `leave_no_exact` rimane
irrisolto. Altri esiti e conflitti sono separati. Per misurare un backlog
serve un export locale con i campi accettati dal CLI. Non rimuovere segnali
o conflitti non supportati per forzare un risultato: tali righe richiedono
revisione separata, non la sostituzione con valori inventati.

### Tentativo di raccolta mirata (14 dicembre 2026)

Nessuna richiesta a Easycosmetic è stata effettuata: in questa sessione
non sono disponibili `flyctl`, credenziali Fly o un URL database, né i
moduli locali `requests`, `bs4` e `sqlalchemy`. Quindi non è possibile
verificare lo stato corrente dello store e `retailer_cooldowns` prima del
fetch. Questa è una limitazione dell'ambiente, non prova che Easycosmetic
sia irraggiungibile o in cooldown.

Il ciclo in `backend/app/workers/automation.py` filtra i cooldown ma
invoca anche `_run_shopify`; non è adatto a un run solo Easycosmetic.
`backend/scripts/coverage_discovery_batch.py` usa più retailer e non
espone un'opzione CLI per selezionarne uno. Il workflow mirato Liquid
Brun controlla lo stato `active`, ma non verifica il cooldown persistito
e può scrivere/promuovere offerte. Nessuno di questi percorsi è stato
avviato. La fixture sopra resta l'unica evidenza valutata: baseline e
proiezione sono entrambe zero `no_exact` su quella singola riga; non
sono una misura del backlog reale o del seed Tier A di produzione.

Per riprodurre la verifica locale dei prerequisiti senza mostrare segreti:

```sh
command -v flyctl || echo "flyctl assente"
python -c 'import importlib.util,os; print("moduli:", {x: bool(importlib.util.find_spec(x)) for x in ("requests","bs4","sqlalchemy")}); print("DB configurato:", bool(os.getenv("SCENTHUNTER_CATALOG_DATABASE_URL") or os.getenv("DATABASE_URL"))); print("Fly configurato:", bool(os.getenv("FLY_API_TOKEN")))'
```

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
