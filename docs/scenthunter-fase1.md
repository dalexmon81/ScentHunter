# Fase 1 — copertura 3 retailer

- Prezzo/ml in API scheda: `price_per_ml` da prezzo verificato/formato.
- Totale spedizione: solo regole verificate retailer+destinazione
  (screenshot Piero 2026-12-12). Easycosmetic: AT 4,99 €,
  Benelux/FR 7,99 €, IT 9,99 €. Sabina: 7,50 € (GLS-EU) sotto 39 €,
  gratis sopra 39 €. Parfumzentrum sotto 99 €: DE 4,99, LU 9,99,
  FR 10,99, BE 12,20, IT 12,90 €; gratis ≥99 € ovunque.
  Altrove `total_price=null`, "spedizione non verificata".
- Pending raggruppati: `pending_diagnosis.diagnose()` motivi+esempi+classe
  (fixable_matching/catalog_gap/not_sellable_or_unknown) per diagnosi
  giornaliera automazione. Cause principali già corrette: nome esatto
  (man/woman, Christian Dior, concentrazione nel nome), identità
  incompleta (slug Easycosmetic, formato titolo Parfumzentrum, ES Sabina).
- GTIN: candidati solo da campi/label/meta espliciti + GS1 valido;
  attach solo via gate matching esistente, mai SKU/titolo.
- Uscita fase: ≥60% varianti offerta fresca, buchi classificati.
  Automazione Fase0 ruota; questo staging non lancia blocchi manuali.
