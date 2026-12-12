# Fase 1 — copertura 3 retailer

- Prezzo/ml in API scheda: `price_per_ml` da prezzo verificato/formato.
- Totale spedizione: solo regole verificate retailer+destinazione
  (Parfumzentrum DE 4,99 €, gratis ≥99 €; Sabina ES gratis >39 €,
  costo base non verificato). Altrove `total_price=null`,
  "spedizione non verificata". Destinazione default LU = non verificata
  finché non provata su pagina retailer.
- Pending raggruppati: `pending_diagnosis.diagnose()` motivi+esempi+classe
  (fixable_matching/catalog_gap/not_sellable_or_unknown) per diagnosi
  giornaliera automazione. Cause principali già corrette: nome esatto
  (man/woman, Christian Dior, concentrazione nel nome), identità
  incompleta (slug Easycosmetic, formato titolo Parfumzentrum, ES Sabina).
- GTIN: candidati solo da campi/label/meta espliciti + GS1 valido;
  attach solo via gate matching esistente, mai SKU/titolo.
- Uscita fase: ≥60% varianti offerta fresca, buchi classificati.
  Automazione Fase0 ruota; questo staging non lancia blocchi manuali.
