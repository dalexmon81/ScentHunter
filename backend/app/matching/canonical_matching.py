"""Database-native, conservative matching for canonical fragrance variants.

Matching order is exact GTIN, an existing retailer-item association, a trusted
exact retailer-title alias, then a fully specified deterministic identity.
Missing variant attributes never act as wildcards: they remain unresolved for
review. Ambiguous aliases stop matching; absent aliases preserve the legacy
fallback boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Brand, BrandAlias, Fragrance, FragranceAlias, Offer,
    ProductVariant, ProductVariantAlias, ProductVariantGtin, Store, StoreProduct,
)
from app.catalog.normalization import (
    build_identity, extract_concentration, extract_size_from_text,
    normalize_brand, normalize_fragrance_name,
    normalize_gtin, normalize_retailer_product_id, normalize_text,
)


@dataclass(frozen=True)
class CanonicalMatch:
    product_variant_id: UUID
    method: str
    confidence: Decimal
    reason: str


@dataclass(frozen=True)
class CanonicalMatchResult:
    match: CanonicalMatch | None
    reason: str


def _gtin(value: Any) -> str | None:
    """Compatibility wrapper around the shared GS1 GTIN validator."""
    return normalize_gtin(value)


def _fragrance_name_from_title(title: str, brand: str | None) -> str:
    """Remove an explicit retailer brand attribution before exact name matching.

    Some Shopify titles use "Fragrance by Brand" rather than prefixing the
    brand. Only the literal, source-supplied brand phrase is removed.
    """
    normalized_title = normalize_text(title)
    # Retailer titles carry the full brand attribution ("Christian Dior
    # Sauvage ... (man)") while the catalog brand is the alias target
    # ("Dior"): strip either the raw brand phrase or its normalized alias,
    # longest first, never a substring.
    brand_forms = sorted(
        {normalize_text(brand or ""), normalize_brand(brand or "")} - {""},
        key=len, reverse=True,
    )
    for brand_form in brand_forms:
        if normalized_title.startswith(brand_form + " "):
            return normalized_title[len(brand_form) + 1:]
    for brand_form in brand_forms:
        attribution = f" by {brand_form}"
        if attribution in f" {normalized_title} ":
            normalized_title = normalized_title.split(attribution, 1)[0].strip()
            break
    return normalized_title


_RETAILER_GENDER_SUFFIXES = {
    "man", "men", "herren", "male", "woman", "women", "damen", "female",
    "uomo", "donna", "homme", "femme", "hombre", "mujer", "heren", "dames",
}


def _without_trailing_gender_suffix(normalized_fragrance: str) -> str:
    """Drop trailing retailer gender descriptors ("... 100 ml (man)").

    Parfumzentrum titles end with "(man)"/"(woman)"; the token survives
    normalize_fragrance_name, so a re-fetch of an already-associated product
    derived "liquid brun man" and conflicted with canonical "liquid brun"
    (2026-12-11). Only used as a fallback comparison in the conflict check:
    an exact match is tried first, so a fragrance genuinely named e.g.
    "212 Men" still matches itself and is never collapsed onto "212" when
    the retailer title carries the full name.
    """
    tokens = normalized_fragrance.split()
    while len(tokens) > 1 and tokens[-1] in _RETAILER_GENDER_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _variant_metadata_conflicts(session: Session, variant: ProductVariant, record: dict) -> list[str]:
    """Reject an identifier match when supplied metadata contradicts its variant."""
    fragrance = session.get(Fragrance, variant.fragrance_id)
    brand = session.get(Brand, fragrance.brand_id) if fragrance is not None else None
    if fragrance is None or brand is None:
        return ["canonical_identity_missing"]

    title = record.get("title") or record.get("raw_name")
    brand_value = record.get("brand") or record.get("brand_raw")
    fragrance_value = record.get("fragrance")
    if not fragrance_value and title:
        fragrance_value = _fragrance_name_from_title(str(title), str(brand_value or ""))

    identity = build_identity(
        brand=str(brand_value) if brand_value else None,
        fragrance_name=str(fragrance_value) if fragrance_value else None,
        title=str(title) if title else None,
        concentration=str(record.get("concentration")) if record.get("concentration") else None,
        size_ml=record.get("size_ml"),
        is_tester=record.get("is_tester"),
        is_refill=record.get("is_refill"),
        is_gift_set=record.get("is_gift_set"),
        is_mini=record.get("is_mini"),
        is_multi_pack=record.get("is_multi_pack"),
        market=record.get("market") or record.get("country"),
    )
    conflicts: list[str] = []
    if identity.brand and identity.brand != normalize_brand(brand.name):
        if _brand_ids_for_alias(session, str(brand_value), market=record.get("market") or record.get("country")) != {brand.id}:
            conflicts.append("brand")
    if identity.fragrance and identity.fragrance != normalize_fragrance_name(fragrance.name):
        # A trailing retailer gender descriptor ("(man)") is format
        # metadata, not a different fragrance: if the name matches once it
        # is dropped, there is no conflict. Exact match above runs first.
        if _without_trailing_gender_suffix(identity.fragrance) != normalize_fragrance_name(fragrance.name):
            if _fragrance_ids_for_alias(
                session, brand_ids={brand.id}, fragrance_value=str(fragrance_value or ""),
                market=record.get("market") or record.get("country"),
            ) != {fragrance.id}:
                conflicts.append("fragrance")
    canonical_concentration = extract_concentration(variant.concentration, market=record.get("market") or record.get("country"))
    if identity.concentration and identity.concentration != canonical_concentration:
        conflicts.append("concentration")
    if identity.size_ml is not None and identity.size_ml != variant.size_ml:
        conflicts.append("size_ml")
    if identity.is_multi_pack is True:
        conflicts.append("multi_pack_requires_distinct_variant")
    for field_name in ("is_tester", "is_refill", "is_gift_set", "is_mini"):
        source_value = getattr(identity, field_name)
        canonical_value = getattr(variant, field_name)
        if source_value is not None and canonical_value is not None and source_value is not canonical_value:
            conflicts.append(field_name)
    return conflicts


# Backward-compatible private alias used by the legacy service re-export.
_gtin_metadata_conflicts = _variant_metadata_conflicts


_TRUSTED_ALIAS_STATES = ("verified", "legacy")


def _alias_locale_scope(market: str | None) -> set[str]:
    """Return locale tags valid for a country-level market without guessing a language.

    'und' aliases are market-neutral. Region-tagged aliases are accepted for
    the requested country (including multilingual BE and LU); aliases tagged
    for another country are never borrowed across markets.
    """
    country = market.strip().upper() if isinstance(market, str) else ""
    if not country:
        return {"und"}
    return {"und", country, f"und-{country}", f"fr-{country}", f"de-{country}",
            f"nl-{country}", f"it-{country}", f"lb-{country}"}


def _brand_ids_for_alias(
    session: Session, brand_value: str, *, market: str | None = None,
) -> set[UUID]:
    normalized = normalize_brand(brand_value)
    ids = set(session.scalars(
        select(Brand.id).where(Brand.normalized_name == normalized)
    ).all())
    alias_forms = {normalized, normalize_text(brand_value)}
    ids.update(session.scalars(
        select(BrandAlias.brand_id).where(
            BrandAlias.normalized_alias.in_(alias_forms),
            BrandAlias.locale.in_(_alias_locale_scope(market)),
            BrandAlias.verification_status.in_(_TRUSTED_ALIAS_STATES),
        )
    ).all())
    return ids


def _fragrance_ids_for_alias(
    session: Session, *, brand_ids: set[UUID], fragrance_value: str,
    market: str | None = None,
) -> set[UUID]:
    if not brand_ids:
        return set()
    normalized = normalize_fragrance_name(fragrance_value)
    alias_forms = {normalized, normalize_text(fragrance_value)}
    ids = set()
    fragrances = session.scalars(
        select(Fragrance).where(Fragrance.brand_id.in_(brand_ids))
    ).all()
    for fragrance in fragrances:
        if normalize_fragrance_name(fragrance.name) == normalized:
            ids.add(fragrance.id)
    if not ids:
        # Parfumzentrum titles end with a gender descriptor ("... 100 ml
        # (man)"/"(woman)") that survives normalize_fragrance_name, so the
        # deterministic match derived "wanted man" against catalog "wanted"
        # and every such hole fell through to the legacy matcher
        # (fill-holes 2026-12-11). Exact match above runs first, so a
        # fragrance genuinely named e.g. "212 Men" still matches itself;
        # only when nothing matches exactly is the trailing descriptor
        # dropped on both sides.
        stripped = _without_trailing_gender_suffix(normalized)
        if stripped != normalized:
            for fragrance in fragrances:
                if _without_trailing_gender_suffix(
                    normalize_fragrance_name(fragrance.name)
                ) == stripped:
                    ids.add(fragrance.id)
    ids.update(session.scalars(
        select(FragranceAlias.fragrance_id).where(
            FragranceAlias.normalized_alias.in_(alias_forms),
            FragranceAlias.locale.in_(_alias_locale_scope(market)),
            FragranceAlias.verification_status.in_(_TRUSTED_ALIAS_STATES),
        )
    ).all())
    return set(session.scalars(
        select(Fragrance.id).where(
            Fragrance.id.in_(ids),
            Fragrance.brand_id.in_(brand_ids),
        )
    ).all()) if ids else set()


def _verified_variant_alias_match(
    session: Session, *, store_id: UUID, title: str,
) -> CanonicalMatchResult | None:
    normalized = normalize_text(title)
    if not normalized:
        return None
    variant_ids = set(session.scalars(
        select(ProductVariantAlias.product_variant_id).where(
            ProductVariantAlias.normalized_alias == normalized,
            ProductVariantAlias.verification_status.in_(_TRUSTED_ALIAS_STATES),
            (ProductVariantAlias.store_id == store_id) | ProductVariantAlias.store_id.is_(None),
        )
    ).all())
    if len(variant_ids) > 1:
        return CanonicalMatchResult(None, "ambiguous_product_variant_alias")
    if len(variant_ids) == 1:
        variant = session.get(ProductVariant, next(iter(variant_ids)))
        if variant is None:
            return CanonicalMatchResult(None, "product_variant_alias_target_missing")
        return CanonicalMatchResult(CanonicalMatch(
            variant.id, "verified_variant_alias", Decimal("0.990"),
            "exact_verified_retailer_title_alias",
        ), "matched")
    return None


def resolve_canonical_variant(
    session: Session, *, store_id: UUID, external_product_id: str | None,
    record: dict,
) -> CanonicalMatchResult:
    """Resolve one product using database identities only; never consult legacy IDs."""
    if not record.get("market") and not record.get("country"):
        store = session.get(Store, store_id)
        if store is not None and store.country:
            record = {**record, "market": store.country}
    raw_gtin_values = [
        record.get(field) for field in ("gtin", "ean", "barcode", "barcode_number")
        if record.get(field) not in (None, "")
    ]
    normalized_gtins = [_gtin(value) for value in raw_gtin_values]
    if any(value is None for value in normalized_gtins):
        return CanonicalMatchResult(None, "invalid_gtin_or_check_digit")
    distinct_gtins = set(normalized_gtins)
    if len(distinct_gtins) > 1:
        return CanonicalMatchResult(None, "conflicting_gtin_values")
    gtin = next(iter(distinct_gtins), None)
    if gtin:
        evidence_variant_ids = set(session.scalars(
            select(ProductVariantGtin.product_variant_id).where(
                ProductVariantGtin.normalized_gtin == gtin,
                ProductVariantGtin.verification_status == "verified",
            )
        ).all())
        # ProductVariant.gtin is retained for historical display/import
        # compatibility only. Without a provenance record marked verified,
        # it must never authorize an exact canonical match.
        if len(evidence_variant_ids) > 1:
            return CanonicalMatchResult(None, "ambiguous_gtin")
        if len(evidence_variant_ids) == 1:
            variant = session.get(ProductVariant, next(iter(evidence_variant_ids)))
            if variant is None:
                return CanonicalMatchResult(None, "gtin_canonical_variant_missing")
            conflicts = _variant_metadata_conflicts(session, variant, record)
            if conflicts:
                return CanonicalMatchResult(
                    None, "gtin_metadata_conflict:" + ",".join(conflicts)
                )
            return CanonicalMatchResult(CanonicalMatch(
                variant.id, "gtin_exact", Decimal("1.000"), "exact_gtin_match"
            ), "matched")

    external_id = normalize_retailer_product_id(
        external_product_id or record.get("external_product_id")
    ) or ""
    title = record.get("title") or record.get("raw_name")
    if external_id:
        retailer_product = session.scalar(select(StoreProduct).where(
            StoreProduct.store_id == store_id,
            StoreProduct.external_product_id == external_id,
        ).limit(1))
        existing_offer = session.scalar(select(Offer).where(
            Offer.store_id == store_id,
            Offer.external_product_id == external_id,
            Offer.product_variant_id.is_not(None),
        ).limit(1))
        retailer_variant_id = (
            retailer_product.product_variant_id if retailer_product is not None else None
        )
        offer_variant_id = (
            existing_offer.product_variant_id if existing_offer is not None else None
        )
        if (
            retailer_variant_id is not None and offer_variant_id is not None
            and retailer_variant_id != offer_variant_id
        ):
            return CanonicalMatchResult(None, "retailer_identity_conflict")
        known_variant_id = retailer_variant_id or offer_variant_id
        if known_variant_id is not None:
            known_variant = session.get(ProductVariant, known_variant_id)
            if known_variant is None:
                return CanonicalMatchResult(None, "retailer_identity_target_missing")
            conflicts = _variant_metadata_conflicts(session, known_variant, record)
            if conflicts:
                return CanonicalMatchResult(
                    None, "retailer_identity_metadata_conflict:" + ",".join(conflicts)
                )
            return CanonicalMatchResult(CanonicalMatch(
                known_variant_id, "store_external_id",
                Decimal("0.990"), "known_store_external_product_association"
            ), "matched")

    if title:
        alias_result = _verified_variant_alias_match(
            session, store_id=store_id, title=str(title),
        )
        if alias_result is not None:
            if alias_result.match is None:
                return alias_result
            variant = session.get(ProductVariant, alias_result.match.product_variant_id)
            if variant is None:
                return CanonicalMatchResult(None, "product_variant_alias_target_missing")
            conflicts = _variant_metadata_conflicts(session, variant, record)
            if not record.get("fragrance"):
                conflicts = [item for item in conflicts if item != "fragrance"]
            if conflicts:
                return CanonicalMatchResult(
                    None, "variant_alias_metadata_conflict:" + ",".join(conflicts)
                )
            return alias_result

    brand_value = record.get("brand") or record.get("brand_raw")
    fragrance_value = record.get("fragrance")
    if not fragrance_value and title:
        fragrance_value = _fragrance_name_from_title(str(title), str(brand_value or ""))
    # Some retailer feeds expose concentration only in the product title
    # (for example "... Eau de Parfum") rather than a dedicated field.
    # Derive it from that explicit source text before declaring the identity
    # incomplete; this keeps the deterministic database match strict.
    concentration = record.get("concentration") or (
        extract_concentration(str(title), market=record.get("market") or record.get("country")) if title else None
    )
    size_ml = record.get("size_ml")
    if not size_ml and title:
        # Same explicit-source derivation as concentration above:
        # Parfumzentrum titles carry "... 100 ml (man)" even when the
        # scraper size attribute is missing. extract_size_from_text
        # only accepts one unambiguous volume, so multi-size/set
        # titles stay incomplete instead of guessing.
        size_ml = extract_size_from_text(str(title))
    if not all((brand_value, fragrance_value, concentration, size_ml, title)):
        return CanonicalMatchResult(None, "incomplete_variant_identity")

    identity = build_identity(
        brand=str(brand_value), fragrance_name=str(fragrance_value),
        title=str(title), concentration=str(concentration), size_ml=size_ml,
        is_tester=record.get("is_tester"), is_refill=record.get("is_refill"),
        is_gift_set=record.get("is_gift_set"), is_mini=record.get("is_mini"),
        is_multi_pack=record.get("is_multi_pack"),
        market=record.get("market") or record.get("country"),
    )
    if identity.is_multi_pack is True:
        return CanonicalMatchResult(None, "multi_pack_requires_distinct_variant")
    if not identity.brand or not identity.fragrance or not identity.concentration or identity.size_ml is None:
        return CanonicalMatchResult(None, "incomplete_normalized_variant_identity")
    # A source title is required so absence of tester/refill/gift/mini markers
    # is an explicit negative rather than an unknown value.
    if any(value is None for value in (
        identity.is_tester, identity.is_refill, identity.is_gift_set, identity.is_mini
    )):
        return CanonicalMatchResult(None, "unknown_sellable_format")

    # Fragrance slugs are not guaranteed to use the same tokenizer. Filter
    # normalized names in Python after narrowing by the exact normalized brand.
    brand_ids = _brand_ids_for_alias(
        session, str(brand_value),
        market=record.get("market") or record.get("country"),
    )
    if len(brand_ids) > 1:
        return CanonicalMatchResult(None, "ambiguous_brand_alias")
    if not brand_ids:
        return CanonicalMatchResult(None, "no_canonical_variant_match")
    fragrance_ids = _fragrance_ids_for_alias(
        session, brand_ids=brand_ids, fragrance_value=str(fragrance_value),
        market=record.get("market") or record.get("country"),
    )
    if not fragrance_ids:
        return CanonicalMatchResult(None, "no_canonical_variant_match")
    candidates = session.scalars(
        select(ProductVariant).where(
            ProductVariant.fragrance_id.in_(fragrance_ids)
        )
    ).all()
    matched = []
    for variant in candidates:
        fragrance = session.get(Fragrance, variant.fragrance_id)
        if fragrance is None:
            continue
        if fragrance.id not in fragrance_ids:
            continue
        if extract_concentration(variant.concentration) != identity.concentration:
            continue
        if (
            variant.size_ml == identity.size_ml
            and variant.is_tester is identity.is_tester
            and variant.is_refill is identity.is_refill
            and variant.is_gift_set is identity.is_gift_set
            and variant.is_mini is identity.is_mini
        ):
            matched.append(variant)
    if len(matched) == 1:
        return CanonicalMatchResult(CanonicalMatch(
            matched[0].id, "deterministic_variant",
            Decimal("0.950"), "exact_normalized_variant_attributes"
        ), "matched")
    if len(matched) > 1:
        return CanonicalMatchResult(None, "ambiguous_canonical_variant")
    return CanonicalMatchResult(None, "no_canonical_variant_match")
