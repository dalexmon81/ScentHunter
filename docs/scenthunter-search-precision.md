# Ricerca precisa (Hugo Boss troppo larga)

Osservato 2026-12-12: query ampia "Hugo Boss" = 30 prodotti/116 offerte con
risultati non pertinenti. Causa: `search_catalog` cerca ogni token con
substring `contains` su brand OR nome OR concentrazione; "boss" combacia
dentro altre parole e i token possono combaciare in campi diversi senza che
il brand sia Hugo Boss.

## Modulo staging
`backend/app/search/search_precision.py`, logica pura senza DB/retailer:
- token interi normalizzati (accenti/punteggiatura), mai substring interna
  (`boss` != `bossy`, `dior` != `diorama`); prefisso solo autocomplete
  esplicito `allow_prefix=True`, token >= 3, a inizio parola.
- brand riconosciuto (frase piu' lunga, alias: Hugo Boss/BOSS/Hugo,
  Christian Dior/Dior, Armani, YSL, Gaultier, Rabanne...) = filtro duro sul
  brand canonico; token restanti obbligatori nel nome.
- multi-token senza brand: tutti i token nello stesso candidato, niente
  risultati parziali.
- concentrazione (edp/edt/eau de parfum intense/...) e formato (100/100ml)
  selettori duri; `intense` e' identita', mai rimosso.
- descrittori (spray/vaporisateur) ignorati solo se resta un token vero;
  query di soli descrittori = zero risultati.
- ranking pertinenza: nome esatto > tutti i token > prefisso > solo brand;
  a parita' nome piu' corto prima. Commissioni mai nel ranking; ordinamento
  offerte per totale reale dentro la scheda invariato.
- typo: `suggest` solo a zero risultati esatti (distanza 1, token >= 5),
  mai sostituzione automatica.

## Integrazione (da fare in PR, verificare diff vs main)
1. In `search_catalog`, usare `parse_query(query, known_brands=<brand DB>)`
   per i selettori duri e mantenere i gate offerte/freschezza esistenti.
2. Prefiltro SQL largo ammesso solo come recupero candidati; prima di
   costruire `results`, applicare `rank_results` sui gruppi
   brand/nome/concentrazione/formati e usare il suo ordine al posto del
   sort alfabetico finale.
3. Esporre `_search_reasons` solo in debug, non in UI.
4. Misurare prima/dopo su query reali (Hugo Boss, Dior, Azzaro, Liquid
   Brun, Hawas Kobra): conteggio prodotti/offerte e pertinenti in top 10.
   Attivare solo se nessun prodotto test sparisce.
