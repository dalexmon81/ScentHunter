/* Scheda prodotto: totale reale, prezzo/ml, storico vero.
   Dati solo da API: total_price null => "spedizione non verificata",
   price_per_ml null => nascosto, storico <3 punti => niente grafico. */
(function(){"use strict";
var STR={it:{total:"Totale",ship:"spedizione",free:"gratis",unverified:"spedizione non verificata",oos:"esaurito",history:"Storico prezzi",nodata:"Storico in accumulo: servono almeno 3 giorni di dati veri."},
fr:{total:"Total",ship:"livraison",free:"gratuite",unverified:"livraison non vérifiée",oos:"rupture de stock",history:"Historique des prix",nodata:"Historique en cours : 3 jours de données réelles minimum."},
de:{total:"Gesamt",ship:"Versand",free:"gratis",unverified:"Versand nicht verifiziert",oos:"ausverkauft",history:"Preisverlauf",nodata:"Verlauf wird gesammelt: mindestens 3 Tage echte Daten nötig."},
en:{total:"Total",ship:"shipping",free:"free",unverified:"shipping not verified",oos:"out of stock",history:"Price history",nodata:"History accumulating: at least 3 days of real data needed."},
nl:{total:"Totaal",ship:"verzendkosten",free:"gratis",unverified:"verzendkosten niet geverifieerd",oos:"uitverkocht",history:"Prijsgeschiedenis",nodata:"Geschiedenis wordt verzameld: minstens 3 dagen echte gegevens nodig."}};
function s(lang){return STR[lang]||STR.it;}
function esc(v){return String(v==null?"":v).replace(/[&<>"']/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function offerLine(o,lang){var t=s(lang);var parts=[esc(o.retailer||o.store||""),esc(o.price)+" €"];
 if(o.price_per_ml!=null)parts.push(esc(o.price_per_ml)+" €/ml");
 if(o.total_price!=null)parts.push(t.total+" "+esc(o.total_price)+" € ("+t.ship+" "+(o.shipping_cost==="0.00"?t.free:esc(o.shipping_cost)+" €")+")");
 else parts.push(esc(o.shipping_label||t.unverified));
 if(o.in_stock===false)parts.push(t.oos);
 return parts.join(" · ");}
function sparkline(series){if(!series||series.length<3)return "";
 var prices=series.map(function(p){return parseFloat(p.price);});
 if(prices.some(isNaN))return "";
 var min=Math.min.apply(null,prices),max=Math.max.apply(null,prices),span=(max-min)||1;
 var pts=prices.map(function(p,i){return (i/(prices.length-1)*100).toFixed(1)+","+(28-(p-min)/span*24).toFixed(1);}).join(" ");
 return '<svg class="sh-spark" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true"><polyline points="'+pts+'" fill="none" stroke="currentColor" stroke-width="2"/></svg>';}
function historyBlock(h,lang){var t=s(lang);
 if(!h||!h.show_chart||!h.series||h.series.length<3)
   return '<section class="sh-history"><h3>'+t.history+'</h3><p>'+t.nodata+'</p></section>';
 return '<section class="sh-history"><h3>'+t.history+'</h3>'+sparkline(h.series)+
  '<p>'+esc(h.min)+'–'+esc(h.max)+' € · '+esc(h.points)+' giorni</p></section>';}
function renderCard(product,offers,history,lang){
 var lines=(offers||[]).map(function(o){return "<li>"+offerLine(o,lang)+"</li>";}).join("");
 return '<article class="sh-card"><h2>'+esc(product.brand)+" "+esc(product.name)+"</h2>"+
  '<p>'+esc(product.concentration||"")+" "+esc(product.size_ml||"")+" ml</p><ul>"+lines+"</ul>"+
  historyBlock(history,lang)+"</article>";}
window.ScentHunterCard={offerLine:offerLine,sparkline:sparkline,historyBlock:historyBlock,renderCard:renderCard};
})();
