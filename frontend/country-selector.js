/* ScentHunter selettore Paese (Fase 1/7).
   LU BE FR DE IT NL. Prima visita: rilevamento approssimativo da
   navigator.language (regione) con default LU. Scelta salvata sul
   dispositivo (localStorage) e prioritaria. Al cambio: evento
   "scenthunter:country" + callback, la ricerca si rilancia con
   ?country=XX e il backend ricalcola totale/ordinamento.
   Spedizione non verificata: il backend manda total_price=null e
   shipping_label; qui si mostra l'etichetta, mai un totale inventato. */
(function () {
  "use strict";
  var COUNTRIES = [
    ["LU", "Lussemburgo", "🇱🇺"], ["BE", "Belgio", "🇧🇪"],
    ["FR", "Francia", "🇫🇷"], ["DE", "Germania", "🇩🇪"],
    ["IT", "Italia", "🇮🇹"], ["NL", "Paesi Bassi", "🇳🇱"]
  ];
  var KEY = "scenthunter_country";
  function supported(code) {
    return COUNTRIES.some(function (c) { return c[0] === code; });
  }
  function detect() {
    var langs = (navigator.languages && navigator.languages.length)
      ? navigator.languages : [navigator.language || ""];
    for (var i = 0; i < langs.length; i++) {
      var region = String(langs[i]).split("-")[1];
      if (region && supported(region.toUpperCase())) return region.toUpperCase();
    }
    return "LU";
  }
  function current() {
    var saved = null;
    try { saved = localStorage.getItem(KEY); } catch (e) {}
    return supported(saved) ? saved : detect();
  }
  function set(code) {
    if (!supported(code)) code = "LU";
    try { localStorage.setItem(KEY, code); } catch (e) {}
    document.dispatchEvent(new CustomEvent("scenthunter:country", { detail: { country: code } }));
    return code;
  }
  function withCountry(url, code) {
    var u = new URL(url, location.origin);
    u.searchParams.set("country", supported(code) ? code : current());
    return u.pathname + u.search;
  }
  function totalLabel(offer) {
    if (offer.total_price != null) {
      return "Totale " + offer.total_price + " € (spedizione " +
        (offer.shipping_cost === "0.00" ? "gratis" : offer.shipping_cost + " €") + ")";
    }
    return offer.shipping_label || "spedizione non verificata";
  }
  function init(mount, onChange) {
    var sel = document.createElement("select");
    sel.id = "sh-country"; sel.setAttribute("aria-label", "Paese di consegna");
    COUNTRIES.forEach(function (c) {
      var o = document.createElement("option");
      o.value = c[0]; o.textContent = c[2] + " " + c[1];
      sel.appendChild(o);
    });
    sel.value = current();
    sel.addEventListener("change", function () {
      var code = set(sel.value);
      if (onChange) onChange(code);
    });
    (mount || document.body).appendChild(sel);
    return sel;
  }
  window.ScentHunterCountry = {
    COUNTRIES: COUNTRIES, current: current, set: set,
    detect: detect, withCountry: withCountry, totalLabel: totalLabel, init: init
  };
})();
