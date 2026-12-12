# Integrazione visiva ScentHunter
Header: `ScentHunterHeader.init(el, ({country,language}) => relaunch())`,
chiamate con `ScentHunterHeader.withParams(url)` (?country=&lang=).
Paese e lingua indipendenti, scelte salvate su dispositivo, default
lingua da Paese (LU/BE/FR fr, DE de, IT it, NL nl).
Scheda: `ScentHunterCard.renderCard(product, offers, history, lang)`;
backend `card_view(product, offers, history, language, country)`.
Regole: totale solo con spedizione verificata altrimenti etichetta
localizzata e offerta in coda; prezzo/ml solo con formato noto;
storico grafico solo >=3 giorni veri, niente interpolazione;
ordinamento per totale reale, commissioni mai coinvolte.
Da collegare: route ricerca passa country/lang, header monta selettori,
scheda consuma history_summary esistente. Verificare diff vs main.
