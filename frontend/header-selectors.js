/* Header ScentHunter: Paese consegna + lingua UI, indipendenti.
   Paese LU/BE/FR/DE/IT/NL -> ?country=XX (totale/spedizione backend).
   Lingua it/fr/de/en/nl -> ?lang=xx, default da Paese, scelta salvata.
   Nessun totale calcolato qui: solo backend, mai inventato. */
(function(){"use strict";
var COUNTRIES=[["LU","Lussemburgo","🇱🇺"],["BE","Belgio","🇧🇪"],["FR","Francia","🇫🇷"],["DE","Germania","🇩🇪"],["IT","Italia","🇮🇹"],["NL","Paesi Bassi","🇳🇱"]];
var LANGS=[["it","Italiano"],["fr","Français"],["de","Deutsch"],["en","English"],["nl","Nederlands"]];
var DEFAULT_LANG={LU:"fr",BE:"fr",FR:"fr",DE:"de",IT:"it",NL:"nl"};
function ok(list,v){return list.some(function(x){return x[0]===v;});}
function saved(k){try{return localStorage.getItem(k);}catch(e){return null;}}
function save(k,v){try{localStorage.setItem(k,v);}catch(e){}}
function country(){var s=saved("scenthunter_country");return ok(COUNTRIES,s)?s:"LU";}
function language(){var s=saved("scenthunter_lang");return ok(LANGS,s)?s:(DEFAULT_LANG[country()]||"it");}
function emit(name,detail){document.dispatchEvent(new CustomEvent(name,{detail:detail}));}
function setCountry(c){if(!ok(COUNTRIES,c))c="LU";save("scenthunter_country",c);emit("scenthunter:country",{country:c});return c;}
function setLanguage(l){if(!ok(LANGS,l))l=language();save("scenthunter_lang",l);document.documentElement.lang=l;emit("scenthunter:language",{language:l});return l;}
function withParams(url){var u=new URL(url,location.origin);u.searchParams.set("country",country());u.searchParams.set("lang",language());return u.pathname+u.search;}
function select(id,label,items,value,onchange){var s=document.createElement("select");s.id=id;s.setAttribute("aria-label",label);
 items.forEach(function(i){var o=document.createElement("option");o.value=i[0];o.textContent=(i[2]?i[2]+" ":"")+i[1];s.appendChild(o);});
 s.value=value;s.addEventListener("change",function(){onchange(s.value);});return s;}
function init(mount,onChange){var wrap=document.createElement("div");wrap.className="sh-header-selectors";
 var cs=select("sh-country","Paese di consegna",COUNTRIES,country(),function(v){setCountry(v);if(onChange)onChange({country:country(),language:language()});});
 var ls=select("sh-language","Lingua",LANGS,language(),function(v){setLanguage(v);if(onChange)onChange({country:country(),language:language()});});
 wrap.appendChild(cs);wrap.appendChild(ls);(mount||document.body).appendChild(wrap);
 document.documentElement.lang=language();return wrap;}
window.ScentHunterHeader={COUNTRIES:COUNTRIES,LANGS:LANGS,country:country,language:language,setCountry:setCountry,setLanguage:setLanguage,withParams:withParams,init:init};
})();
