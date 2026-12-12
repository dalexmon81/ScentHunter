# ScentHunter Fase 1 — copertura accelerata (2026-12-12)

Stato: copertura 47/548 varianti con offerta pubblicabile; uscita Fase 1
≥60% = ≥329 varianti, servono +282. Automazione Fase 0 gira da sola ma
lenta: ciclo ogni 30 min (sleep dopo il ciclo), chunk 5 target, modi
fill-holes/discovery alternati.

## Cosa cambia

| Parametro | Prima | Ora | Note |
|---|---|---|---|
| Sleep tra cicli | 30 min | **15 min** | periodo reale = durata ciclo + sleep |
| Chunk target/ciclo | 5 | **8** | clamp codice max 10 |
| Candidati per target | 40 | **15** | un target non mangia più tutto il budget fetch |
| Cap fetch/ciclo | 60 | 60 | invariato, clamp max 80 |
| Deadline ciclo | 8 min | 8 min | invariata, clamp max 10 |
| Sleep tra fetch | 2 s | 2 s | invariato, nessun knob env |
| Cooldown retailer bloccato | 6 h | 6 h | invariato, mai bypass |
| Thread | 1 sequenziale | 1 sequenziale | nessun parallelismo aggiunto |

Tutti i valori env sono **hard-clamped** in `automation.pacing_config()`:
un typo in fly.toml non può martellare i retailer. Il ledger di ogni ciclo
registra ora anche `pacing` e `rss_mb` per osservabilità.

## Throughput atteso (stima, non promessa)

Periodo ciclo ≈ durata (tipica pochi minuti, max 8) + sleep.
Con durata ~4 min: prima ~34 min/periodo → ~42 cicli/giorno × 5 target
≈ 210 target/giorno; ora ~19 min → ~75 cicli × 8 ≈ **600 target/giorno
(~2,9×)**. Il cap fetch/giorno teorico sale da ~2.520 a ~4.500, ma il
limite reale resta fetch+2 s di sleep sequenziali e i candidati/target
ridotti a 15: più breadth (target diversi), meno depth sprecata su
candidati sbagliati dello stesso target. La resa in varianti promosse
dipende dal matching (pending), non solo dal ritmo: se dopo 48 h la
copertura non sale in proporzione, il collo è il matching (Fase 2), non
il pacing — non alzare ulteriormente il ritmo.

## Valutazione OOM 1GB

- **Picco memoria invariato**: stesso singolo thread sequenziale, una
  pagina retailer alla volta, liste target ~1.500 dict, righe varianti
  548. L'accelerazione alza il *duty cycle* (CPU/DB/rete), non il picco
  RSS. Il rischio OOM non cresce in modo materiale.
- **Guardia aggiunta**: se la RSS del solo worker ≥850 MB il ciclo viene
  saltato (log warning, cursore fermo, retry al ciclo dopo) invece di
  spingere la macchina da 1GB — condivisa con uvicorn — verso l'OOM.
- Rischi reali da monitorare, in ordine: (1) CPU shared-1x satura →
  ricerca lenta durante i cicli; (2) quota Neon (crediti esauriti fino
  al 1 gennaio secondo Piero) consumata più in fretta da più cicli;
  (3) blocchi retailer → cooldown 6h già gestito, mai bypass.
- Fallback invariato: 2GB (~$13,19/mese) solo con nuova decisione di
  spesa; prima provare a tornare a ciclo 30/chunk 5 via env (nessun
  redeploy di codice: solo fly.toml).

## Rollback

`SCENTHUNTER_AUTOMATION_CYCLE_MINUTES=30`, `..._CHUNK=5`,
`..._MAX_CANDIDATES=40`→clamp 20 (per tornare esattamente a 40 serve
revert codice; 20 è comunque più prudente dell'originale), oppure kill
switch `SCENTHUNTER_AUTOMATION_ENABLED=0`.
