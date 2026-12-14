# ScentHunter: rinnovo offerte e catalogo arabo

## Problemi osservati (13 dicembre 2026)

- 41 prezzi validi nel sito (dato operativo riferito dall'operatore).
- Le offerte diventano non pubblicabili dopo 24 ore.
- Orioudh espone 1.172 prodotti; il catalogo riconosce una sola fragranza.
- Il catalogo centrale non va ampliato con match fuzzy o prezzi non verificati.

## Modifiche proposte in questo branch

1. Il planner di rinnovo non applica backoff a un'offerta unica che sta per
   scadere: una sole-offer con meno di un'ora di freschezza residua resta
   prioritaria, anche se tentata da poco.
2. Gli errori di singolo prodotto non devono essere classificati come blocco
   dell'intero retailer: il cooldown va applicato solo a un vero blocco HTTP,
   rate-limit o accesso negato.
3. Il catalogo arabo usa la pipeline già presente `catalog_arab.expand_catalog`:
   Tier A per GTIN GS1 verificato con provenienza Perfumemarket (solo product_type
   Perfume) o identità indipendente corroborata da due retailer; Tier B in coda
   revisione per singola fonte senza GTIN.
4. Le nuove identità devono essere riversate nel supplemento catalogo e poi
   sottoposte al seeding controllato esistente. Nessuna offerta viene creata
   direttamente dal file di catalogo.

## Verifiche necessarie prima del rilascio

- Test unitari refresh-first e test di matching Orioudh.
- Dry-run di raccolta completa, contatori per motivo di mancato match.
- Rapporto delle offerte attive per retailer, ore all'expiry, rinnovi riusciti
  e falliti, tasso effettivo di rinnovo.
- La pubblicazione resta vincolata al gate canonical matching, EUR esplicito,
  disponibilità esplicita, URL consentito e freschezza <24h.

## Limiti di questo branch

Il repository non fornisce qui un accesso verificato al database di produzione
né consente di asserire la quantità attuale di offerte dopo le modifiche.
Nessuna migrazione, scrittura sul database, deploy o attivazione di workflow
viene eseguita da queste modifiche.
