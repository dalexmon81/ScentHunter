# Fase 9 — Account, GDPR, alert email (staging, non attivo)

- Account leggero: solo email, Paese, lingua. Niente password in questa fase
  (magic link/double opt-in); minimizzazione dati.
- Double opt-in 48h, token salvati solo come hash, uso singolo.
- Consensi separati: account / alert prezzi / marketing (default no,
  mai pre-spuntato, mai condizione per gli alert).
- Alert solo a email verificata + consenso alert, cooldown 24h;
  disiscrizione un click senza login in ogni email.
- Email: totale solo con spedizione verificata, altrimenti prezzo
  etichettato; disclosure affiliata; ordinamento mai da commissioni.
- GDPR: export portabilità (senza hash), cancellazione con
  anonimizzazione + purge sottoscrizioni, account non verificati
  cancellati dopo 30 giorni.
- Attivazione: provider email transazionale (free tier), SPF/DKIM/DMARC,
  privacy policy + base giuridica, consegna verificata su caselle reali.
  Finché mancano: `enabled:false`, nessun invio.
