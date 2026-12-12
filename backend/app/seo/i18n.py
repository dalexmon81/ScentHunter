"""Lingue Fase 8: IT/FR/DE/EN + NL. Solo stringhe UI/disclosure.

Niente testi di prodotto inventati: nomi/concentrazioni restano dati catalogo.
Paese destinazione (spedizione) e lingua interfaccia sono indipendenti.
"""
from __future__ import annotations

LANGUAGES = ("it", "fr", "de", "en", "nl")
DEFAULT_LANGUAGE = "it"
# Default ragionevole per Paese, sempre modificabile dall'utente.
COUNTRY_DEFAULT_LANGUAGE = {"LU": "fr", "BE": "fr", "FR": "fr",
                            "DE": "de", "IT": "it", "NL": "nl"}
HREFLANG = {"it": "it", "fr": "fr", "de": "de", "en": "en", "nl": "nl"}

STRINGS = {
    "it": {"search": "Cerca un profumo", "best_total": "Miglior totale",
           "shipping_unverified": "spedizione non verificata",
           "out_of_stock": "esaurito", "updated": "aggiornato",
           "affiliate_disclosure": "Alcuni link sono affiliati: possiamo ricevere una commissione, senza costi per te. L'ordinamento è per totale reale e non è mai influenzato dalle commissioni.",
           "compare": "Confronta i prezzi", "per_ml": "/ml"},
    "fr": {"search": "Rechercher un parfum", "best_total": "Meilleur total",
           "shipping_unverified": "livraison non vérifiée",
           "out_of_stock": "rupture de stock", "updated": "mis à jour",
           "affiliate_disclosure": "Certains liens sont affiliés : nous pouvons recevoir une commission, sans coût pour vous. Le classement suit le total réel et n'est jamais influencé par les commissions.",
           "compare": "Comparer les prix", "per_ml": "/ml"},
    "de": {"search": "Parfum suchen", "best_total": "Bester Gesamtpreis",
           "shipping_unverified": "Versand nicht verifiziert",
           "out_of_stock": "ausverkauft", "updated": "aktualisiert",
           "affiliate_disclosure": "Einige Links sind Affiliate-Links: Wir können eine Provision erhalten, ohne Kosten für dich. Die Sortierung folgt dem echten Gesamtpreis und wird nie von Provisionen beeinflusst.",
           "compare": "Preise vergleichen", "per_ml": "/ml"},
    "en": {"search": "Search a perfume", "best_total": "Best total",
           "shipping_unverified": "shipping not verified",
           "out_of_stock": "out of stock", "updated": "updated",
           "affiliate_disclosure": "Some links are affiliate links: we may earn a commission at no cost to you. Ranking is by real total and is never influenced by commissions.",
           "compare": "Compare prices", "per_ml": "/ml"},
    "nl": {"search": "Zoek een parfum", "best_total": "Beste totaal",
           "shipping_unverified": "verzendkosten niet geverifieerd",
           "out_of_stock": "uitverkocht", "updated": "bijgewerkt",
           "affiliate_disclosure": "Sommige links zijn affiliatelinks: wij kunnen een commissie ontvangen, zonder kosten voor jou. De rangschikking volgt het echte totaal en wordt nooit beïnvloed door commissies.",
           "compare": "Prijzen vergelijken", "per_ml": "/ml"},
}

def normalize_language(value, country=None):
    """Lingua esplicita valida > default Paese > IT. Mai indovinare oltre."""
    if isinstance(value, str):
        v = value.strip().lower().replace("_", "-").split("-")[0]
        if v in LANGUAGES:
            return v
    if isinstance(country, str):
        return COUNTRY_DEFAULT_LANGUAGE.get(country.strip().upper(), DEFAULT_LANGUAGE)
    return DEFAULT_LANGUAGE

def t(language, key):
    lang = normalize_language(language)
    return STRINGS[lang].get(key, STRINGS[DEFAULT_LANGUAGE][key])

def disclosure(language):
    return t(language, "affiliate_disclosure")
