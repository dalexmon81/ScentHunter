"""Offline comparison of sanitized legacy and catalog-first search snapshots.

The comparator performs no network calls and never persists search payloads.
Input snapshots must use the small normalized contract documented below.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit
from typing import Any
import unicodedata


def _text(value: Any, field: str, *, optional: bool = False) -> str:
    if value is None and optional:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _brand_key(value: Any) -> str:
    """Apply only the curated brand aliases used by the PostgreSQL seed importer.

    Do not use substring, token-overlap, or punctuation-stripping brand matching:
    those rules can collapse distinct labels into one identity.
    """
    brand = _text(value, "product.brand")
    aliases = {
        "dior": "christian dior",
        "christian dior": "christian dior",
        "nishane": "nishane istanbul",
        "nishane istanbul": "nishane istanbul",
    }
    return aliases.get(brand, brand)


def _name_key(value: Any) -> str:
    """Normalize canonical names conservatively with explicit source aliases only."""
    name = _text(value, "product.name")
    # Exact source spelling aliases already present in product_catalog.json.
    # Do not generalize to accent stripping, punctuation removal, or fuzzy matching.
    aliases = {
        "acqua di gio": "acqua di giò",
        "acqua di giò": "acqua di giò",
        "acqua di gio profondo": "acqua di giò profondo",
        "acqua di giò profondo": "acqua di giò profondo",
    }
    return aliases.get(name, name)


def _number(value: Any, field: str, *, optional: bool = False):
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a valid decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be a valid decimal") from None
    if not result.is_finite() or result < 0:
        raise ValueError(f"{field} must be a finite non-negative decimal")
    return result


def _concentration_key(value: Any) -> str:
    token = _text(value, "product.concentration", optional=True)
    aliases = {
        "eau de parfum": "edp",
        "edp": "edp",
        "eau de parfum intense": "edp_intense",
        "intense eau de parfum": "edp_intense",
        "intense edp": "edp_intense",
        "edp intense": "edp_intense",
        "eau de toilette": "edt",
        "edt": "edt",
        "eau de toilette intense": "edt_intense",
        "intense eau de toilette": "edt_intense",
        "intense edt": "edt_intense",
        "edt intense": "edt_intense",
        "eau de cologne": "edc",
        "edc": "edc",
        "extrait de parfum": "extrait",
        "parfum intense": "parfum_intense",
        "intense parfum": "parfum_intense",
        "eau fraiche": "eau_fraiche",
        "eau fraîche": "eau_fraiche",
    }
    return aliases.get(token, token)


def _product_key(product: Mapping[str, Any]):
    return (
        _brand_key(product.get("brand")),
        _name_key(product.get("name")),
        _concentration_key(product.get("concentration")),
        _number(product.get("size_ml"), "product.size_ml", optional=True),
        _text(product.get("format"), "product.format", optional=True),
    )


def _url_key(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("offer.url must be a non-empty HTTP(S) URL")
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("offer.url must be a non-empty HTTP(S) URL")
    host = parsed.hostname.casefold()
    if parsed.port:
        host = f"{host}:{parsed.port}"
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.lower(), host, path, "", ""))


def _offer_key(offer: Mapping[str, Any], product_key):
    store = _text(offer.get("store"), "offer.store")
    url = offer.get("url")
    if isinstance(url, str) and url.strip():
        identity = ("url", _url_key(url))
    else:
        external_id = _text(
            offer.get("external_product_id"),
            "offer.external_product_id",
            optional=True,
        )
        if not external_id:
            raise ValueError("offer needs url or external_product_id")
        identity = ("external_id", external_id)
    return product_key + (store,) + identity


def _snapshot(payload: Mapping[str, Any]):
    if not isinstance(payload, Mapping):
        raise ValueError("snapshot must be a mapping")
    results = payload.get("results")
    if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
        raise ValueError("snapshot.results must be a sequence")
    products = {}
    offers = {}
    for product in results:
        if not isinstance(product, Mapping):
            raise ValueError("each product must be a mapping")
        product_key = _product_key(product)
        if product_key in products:
            raise ValueError("duplicate product identity in snapshot")
        products[product_key] = True
        product_offers = product.get("offers", [])
        if not isinstance(product_offers, Sequence) or isinstance(product_offers, (str, bytes)):
            raise ValueError("product.offers must be a sequence")
        for offer in product_offers:
            if not isinstance(offer, Mapping):
                raise ValueError("each offer must be a mapping")
            key = _offer_key(offer, product_key)
            if key in offers:
                raise ValueError("duplicate offer identity in snapshot")
            offers[key] = {
                "price": _number(offer.get("price"), "offer.price"),
                "currency": _text(offer.get("currency"), "offer.currency").upper(),
                "availability": _text(offer.get("availability"), "offer.availability"),
                "shipping_cost": _number(
                    offer.get("shipping_cost"), "offer.shipping_cost", optional=True,
                ),
            }
    return products, offers


def compare_search_snapshots(legacy: Mapping[str, Any], catalog: Mapping[str, Any]) -> dict[str, Any]:
    """Compare two sanitized snapshots and return aggregate parity metrics.

    Product identity is brand/name/concentration/size/format. Offer identity is
    product + store + canonical URL (or external product ID when URL is absent).
    Query parameters and fragments are ignored in URL identity. Captured-at
    timestamps are deliberately excluded because snapshots are taken at
    different times; freshness must be measured independently.
    """
    old_products, old_offers = _snapshot(legacy)
    new_products, new_offers = _snapshot(catalog)

    old_product_keys, new_product_keys = set(old_products), set(new_products)
    old_offer_keys, new_offer_keys = set(old_offers), set(new_offers)
    common_offers = old_offer_keys & new_offer_keys

    field_mismatches = []
    for key in sorted(common_offers, key=repr):
        changed = [
            field for field in ("price", "currency", "availability", "shipping_cost")
            if old_offers[key][field] != new_offers[key][field]
        ]
        if changed:
            field_mismatches.append({"fields": changed})

    missing_products = old_product_keys - new_product_keys
    extra_products = new_product_keys - old_product_keys
    missing_offers = old_offer_keys - new_offer_keys
    extra_offers = new_offer_keys - old_offer_keys
    mismatch_entities = (
        len(missing_products) + len(extra_products)
        + len(missing_offers) + len(extra_offers)
        + len(field_mismatches)
    )
    compared_entities = len(old_product_keys | new_product_keys) + len(old_offer_keys | new_offer_keys)
    mismatch_rate = mismatch_entities / compared_entities if compared_entities else 0.0

    return {
        "legacy_product_count": len(old_products),
        "catalog_product_count": len(new_products),
        "legacy_offer_count": len(old_offers),
        "catalog_offer_count": len(new_offers),
        "missing_products_in_catalog": len(missing_products),
        "extra_products_in_catalog": len(extra_products),
        "missing_offers_in_catalog": len(missing_offers),
        "extra_offers_in_catalog": len(extra_offers),
        "offer_field_mismatch_count": len(field_mismatches),
        "offer_field_mismatch_details": field_mismatches,
        "compared_entities": compared_entities,
        "mismatch_rate": mismatch_rate,
        "exact_parity": mismatch_entities == 0,
    }
