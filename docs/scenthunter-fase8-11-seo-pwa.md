# Fase 8 SEO/lingue + Fase 11 PWA (staging, non pushata)

Preparata in parallelo mentre copertura/feed/retailer avanzano.
Logica pura + asset statici, nessuna integrazione forzata, config
`enabled:false` di default.

## Fase 8 — Lingue e SEO
- Lingue IT/FR/DE/EN/NL; default per Paese (LU/BE/FR→FR, DE→DE, IT→IT,
  NL→NL), sempre modificabile; lingua ≠ Paese spedizione.
- Disclosure affiliati tradotta in ogni lingua; ordinamento per totale
  reale mai influenzato da commissioni.
- Pagine variante `/{lang}/profumi/{brand}-{nome}-{concentrazione}-{ml}ml`
  con canonical + hreflang completi.
- Indicizzabile solo con offerta fresca <24h: altrimenti `noindex` e
  nessun prezzo in meta/structured data. GTIN solo se GS1-valido.
- Structured data Product/AggregateOffer solo da offerte fresche vere;
  sitemap solo indicizzabili con `lastmod` = cattura reale.
- Contenuti solo da dati catalogo veri, niente testi prodotto inventati.

## Fase 11 — PWA
- Manifest installabile (192/512/maskable — icone da generare in
  integrazione), display standalone.
- Service worker: shell/statici cache-first versionati; navigazione e
  `/api/` network-first. Offline = pagina offline, **mai prezzi vecchi
  dalla cache spacciati per attuali** (coerente col gate freschezza).
- Prompt installazione mai forzato, dismiss salvato.
- Push alert solo dopo account/GDPR Fase 9 + consenso esplicito.
- App nativa solo con retention/ricavi provati (uscita Fase 11).

## Integrazione (quando si attiva)
1. Route variante server-rendered con `seo_page()` + `/sitemap.xml`.
2. Selettore lingua accanto al selettore Paese esistente.
3. Copiare manifest/SW/offline in root frontend, link nel `<head>`,
   generare icone, verificare installabilità e Lighthouse.
4. Metriche click per Paese/lingua (uscita Fase 8: ≥3 lingue indicizzate,
   traffico organico misurabile). Costo ~0 (+ dominio).
