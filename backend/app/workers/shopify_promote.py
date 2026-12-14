"""Promozione proposte Shopify Orioudh: unico write path, fail-closed.

Dry-run 13 Dec 2026: 1172 proposte da paginazione completa, Liquid Brun
31,85 EUR disponibile identità esatta. Le proposte NON sono offerte:
promuove solo se TUTTO tiene, in una transazione per proposta:
- store 'orioudh' esiste ed è active (attivazione store = decisione
  separata; se inactive/mancante, zero promozioni, ledger onesto);
- evidenza fresca: captured_at <24h e non futura (promote_offer
  timbra captured_at=now, evidenza vecchia falserebbe la freschezza);
- prezzo EUR esplicito >0, disponibilità bool esplicita, URL https
  host orioudh.com con variant id coerente;
- canonical matcher indipendente risolve la variante dal record
  esplicito (brand vendor, titolo, concentrazione, formato): nessun
  match = nessuna promozione, mai variante inventata/creata qui;
- normalize_offer + record_match + promote_offer (gate esistenti).
GTIN assente in products.json: mai da SKU/titolo. Spedizione non
censita: shipping/total restano null a valle, mai inventati.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

STORE_SLUG = "orioudh"
HOST = "orioudh.com"
EVIDENCE_MAX_AGE = timedelta(hours=24)


def shopify_enabled(env=None) -> bool:
    """Opt-in esplicito: solo SCENTHUNTER_SHOPIFY_ENABLED=1 attiva.

    Default spento anche dopo merge: l'attivazione è un passo separato
    (store active + env), kill switch = togliere/0 la variabile.
    """
    env = os.environ if env is None else env
    return str(env.get("SCENTHUNTER_SHOPIFY_ENABLED", "0")).strip() == "1"


def proposal_record(prop, source="orioudh_shopify_products") -> dict:
    """Record esplicito per matcher/normalize; niente inferito.

    Fix matching 13 Dec: fragranza pulita esplicita nel record
    (prima il matcher la derivava dal titolo con suffissi
    concentrazione/formato/gender e perdeva match) e
    concentrazione normalizzata inclusi typo Extract/Extrait
    de Perfume. Import con fallback package Fly backend.app.*.
    """
    try:
        from app.catalog.orioudh_match import (
            extract_fragrance_name, normalize_concentration)
    except ModuleNotFoundError:
        from backend.app.catalog.orioudh_match import (
            extract_fragrance_name, normalize_concentration)
    record = {
        "brand": prop.vendor,
        "fragrance": extract_fragrance_name(prop.title, prop.vendor),
        "title": prop.title,
        # titolo specifico vince sul generico Parfum del parser
        # (Extract de parfum -> Extrait, non Parfum)
        "concentration": (
            normalize_concentration(prop.title)
            if normalize_concentration(prop.concentration)
            in (None, "Parfum")
            else normalize_concentration(prop.concentration))
        or prop.concentration,
        "size_ml": prop.size_ml,
        "price": str(prop.price_eur),
        "currency": "EUR",
        "currency_explicit": True,  # da evidenza valuta-store datata
        "availability": "in_stock" if prop.available else "out_of_stock",
        "product_url": prop.url,
        "external_product_id": prop.url,
        "sku": prop.sku,
        "source": source,
    }
    # GTIN only when the connector proved SKU=GTIN with dated store
    # evidence (Perfumemarket); absent for Orioudh, where
    # products.json carries no usable GTIN.
    if getattr(prop, "gtin", None):
        record["gtin"] = prop.gtin
    return record


def proposal_valid(prop, now=None, retailer=STORE_SLUG,
                   host=HOST) -> str | None:
    """Gate puri pre-DB; ritorna motivo rifiuto o None."""
    now = now or datetime.now(timezone.utc)
    if prop.retailer != retailer:
        return f"retailer_not_{retailer}"
    if not isinstance(prop.available, bool):
        return "availability_ambiguous"
    if not isinstance(prop.price_eur, Decimal) \
            or not prop.price_eur.is_finite() or prop.price_eur <= 0:
        return "price_not_positive_eur"
    if not prop.vendor or not prop.title or not prop.concentration \
            or not prop.size_ml:
        return "incomplete_identity"
    captured = prop.captured_at
    if captured is None:
        return "captured_at_missing"
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=timezone.utc)
    if not (timedelta(0) <= now - captured < EVIDENCE_MAX_AGE):
        return "evidence_stale_or_future"
    url = urlparse(prop.url or "")
    if url.scheme != "https" or url.hostname != host:
        return "url_host_not_allowlisted"
    variant = parse_qs(url.query).get("variant", [None])[0]
    if variant != str(prop.variant_id):
        return "variant_id_mismatch"
    if len(prop.url) > 240:  # external_product_id column bound
        return "url_too_long_for_external_id"
    return None


def store_health_reason(store, retailer):
    if store is None or store.status != "active":
        return "store_not_active"
    if retailer == "perfumemarket" and (
        store.quarantined_at is not None
        or store.consecutive_failures
        or store.last_connector_error
    ):
        return "connector_health_not_clear"
    return None


def make_promote(session_factory, now=None, reasons=None,
                 retailer=STORE_SLUG, host=HOST,
                 source="orioudh_shopify_products"):
    """Ritorna promote(prop)->bool per shopify_daily.run_shopify_daily.

    reasons: Counter opzionale; ogni esito conteggiato per motivo
    esatto (prima bool silenzioso: 1172 proposte/1 promossa senza
    sapere se brand, fragranza, variante o concentrazione).
    """
    def _count(reason):
        if reasons is not None:
            reasons[reason] = reasons.get(reason, 0) + 1

    def promote(prop) -> bool:
        invalid = proposal_valid(prop, now=now, retailer=retailer,
                                 host=host)
        if invalid is not None:
            _count(invalid)
            return False
        from app.matching.canonical_matching import \
            resolve_canonical_variant
        from app.models import IngestionRaw, Store
        from app.offers.normalization import normalize_offer
        from app.offers.persistence import promote_offer, record_match
        from sqlalchemy import select

        record = proposal_record(prop, source=source)
        with session_factory() as session, session.begin():
            store = session.execute(
                select(Store).where(Store.slug == retailer)
            ).scalar_one_or_none()
            health_reason = store_health_reason(store, retailer)
            if health_reason:
                _count(health_reason)
                return False
            canonical = resolve_canonical_variant(
                session, store_id=store.id,
                external_product_id=prop.url, record=record)
            if canonical.match is None:
                _count(canonical.reason or "no_canonical_variant_match")
                return False
            try:
                normalized = normalize_offer(record, retailer=retailer)
            except (TypeError, ValueError):
                _count("normalize_offer_failed")
                return False
            if (normalized.currency != "EUR"
                    or not isinstance(normalized.price, Decimal)
                    or not normalized.price.is_finite()
                    or normalized.price <= 0
                    or normalized.availability
                    not in ("in_stock", "out_of_stock")
                    or not normalized.product_url):
                _count("normalized_offer_invalid")
                return False
            raw = IngestionRaw(
                store_id=store.id,
                external_product_id=prop.url,
                raw_payload=record,
                status="pending",
            )
            session.add(raw)
            session.flush()
            record_match(
                session, ingestion_raw_id=raw.id,
                product_variant_id=canonical.match.product_variant_id,
                method=f"shopify_{retailer}_canonical_gate",
                confidence=canonical.match.confidence,
                reason="unique_explicit_identity",
            )
            promote_offer(
                session, ingestion_raw_id=raw.id, price=normalized.price,
                currency=normalized.currency, url=normalized.product_url,
                availability=normalized.availability,
                source=source,
                confidence=canonical.match.confidence,
            )
        _count("promoted")
        return True

    return promote
