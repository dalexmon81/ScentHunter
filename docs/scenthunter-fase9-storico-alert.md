# Fase 9 anticipata — Storico prezzi e alert (staging, non pushata)

Perché ora: `price_history` si accumula da Fase 0; è il differenziatore 2
e il futuro moat. La logica pura si può preparare in parallelo senza
toccare copertura/feed/nuovi retailer.

## Regole
- Grafico solo con ≥3 giorni di dati veri in-stock; nessuna interpolazione.
- Prezzo comparabile = totale con spedizione verificata se nota, altrimenti
  prezzo prodotto etichettato (`total_includes_shipping=false`).
- Alert: calo ≥1 € e ≥3%, ritorno in stock, o soglia utente; cooldown 24h;
  mai su out-of-stock o totale invalido (< prezzo prodotto).
- Ordinamento e commissioni mai coinvolti.

## Integrazione (quando si attiva)
1. Query read-only su `price_history` per variante → `history_summary`.
2. Scheda prodotto: grafico solo se `show_chart`, min/max/corrente.
3. Account leggeri email+soglia, GDPR, disiscrizione un click;
   invio via email transazionale free tier, consegna verificata.
4. SEO (Fase 8): pagine variante con storico vero = contenuto unico.

## Uscita fase (da ARCHITETTURA.md)
Alert attivi con consegna verificata; ritorni misurabili; storico solo
dove ci sono dati veri. Costo ~0 finché free tier regge.
