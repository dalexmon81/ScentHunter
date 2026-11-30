"""Adapters that convert existing search-engine outputs to the Phase 11 contract.

This module is deliberately side-effect free: it does not execute a search,
open a database session, access retailer sites, persist snapshots, or promote
a rollout. Callers must supply outputs already captured from each engine.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any


def _decimal(value: Any, field: str, *, allow_none: bool = False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a finite non-negative number") from None
    if not number.is_finite() or number < 0:
        raise ValueError(f"{field} must be a finite non-negative number")
    return str(number)


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is missing; this result cannot be compared safely")
    return " ".join(value.split())


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    return " ".join(value.split())


def _legacy_format(record: Mapping[str, Any], match: Mapping[str, Any]) -> str:
    explicit = _optional_text(match.get("format") or record.get("format"))
    if explicit:
        return explicit.casefold()
    flags = (
        ("tester", ("is_tester", "tester")),
        ("refill", ("is_refill", "refill")),
        ("gift_set", ("is_gift_set", "gift_set")),
        ("mini", ("is_mini", "mini")),
    )
    title = " ".join(
        str(record.get(key) or "")
        for key in ("name", "title", "product_name", "format")
    ).casefold()
    active = []
    for label, keys in flags:
        values = [record.get(key) for key in keys if record.get(key) is not None]
        if any(value is True or str(value).strip().casefold() in {"1", "true", "yes"} for value in values):
            active.append(label)
        elif any(value is False or str(value).strip().casefold() in {"0", "false", "no"} for value in values):
            continue
        elif label == "tester" and "tester" in title:
            active.append(label)
        elif label == "refill" and "refill" in title:
            active.append(label)
        elif label == "gift_set" and any(token in title for token in ("gift set", "coffret", "set regalo")):
            active.append(label)
        elif label == "mini" and any(token in title for token in ("miniature", "mini size")):
            active.append(label)
    return "+".join(active) if active else "standard"


def _offer(
    offer: Mapping[str, Any],
    *,
    store: str,
    size_ml: Any,
    external_product_id: Any = None,
) -> dict[str, Any]:
    url = _optional_text(
        offer.get("product_url") or offer.get("url") or offer.get("productUrl")
    )
    external_id = _optional_text(
        offer.get("external_product_id")
        or offer.get("retailer_product_id")
        or offer.get("sku")
        or external_product_id
    )
    price = _decimal(offer.get("price"), "offer.price")
    currency = _required_text(offer.get("currency"), "offer.currency").upper()
    availability = _required_text(offer.get("availability"), "offer.availability")
    shipping = _decimal(
        offer.get("shipping_cost"),
        "offer.shipping_cost",
        allow_none=True,
    )
    normalized = {
        "store": store,
        "url": url,
        "external_product_id": external_id,
        "price": price,
        "currency": currency,
        "availability": availability,
        "shipping_cost": shipping,
        "size_ml": _decimal(size_ml, "offer.size_ml", allow_none=True),
    }
    if not normalized["url"] and not normalized["external_product_id"]:
        raise ValueError("offer needs a URL or retailer external product ID")
    return normalized


def adapt_postgres_catalog_result(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Expand the PostgreSQL public-search response into comparable variant rows.

    PostgreSQL groups public results by fragrance/concentration/packaging and
    places sellable sizes in formats[]. Offers already carry variant_id and
    size_ml. We only compare variants with an actual offer. No concentration
    or format is fabricated; missing product identity fails closed.
    """
    if not isinstance(payload, Mapping):
        raise TypeError("PostgreSQL search payload must be a mapping")
    results = payload.get("results")
    if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
        raise ValueError("PostgreSQL search payload results must be a sequence")

    grouped: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    identity_sources: dict[tuple, set[str]] = {}
    uncomparable: list[dict[str, Any]] = []
    for index, item in enumerate(results):
        if not isinstance(item, Mapping):
            raise ValueError(f"PostgreSQL result {index} must be an object")
        canonical_product_id = _optional_text(item.get("canonical_product_id"))
        if canonical_product_id is None:
            uncomparable.append({
                "index": index,
                "reason": "missing_canonical_product_id",
            })
            continue
        brand = _optional_text(item.get("brand"))
        name = _optional_text(item.get("canonical_name") or item.get("name"))
        group_key = _optional_text(item.get("concentration_group_key"))
        if not brand or not name or not group_key:
            uncomparable.append({
                "index": index,
                "canonical_product_id": canonical_product_id,
                "reason": "missing_canonical_product_fields",
            })
            continue
        key_parts = group_key.split("|")
        concentration = _optional_text(item.get("concentration")) or key_parts[0]
        if not concentration or concentration.casefold() == "unspecified":
            uncomparable.append({
                "index": index,
                "canonical_product_id": canonical_product_id,
                "reason": "missing_concentration",
            })
            continue
        flag_tokens = key_parts[1:5]
        if len(flag_tokens) != 4 or any(flag not in {"0", "1"} for flag in flag_tokens):
            # Nullable packaging flags are valid catalog data, but they do not
            # prove standard packaging. Exclude only this result and preserve
            # the rest of the search comparison.
            uncomparable.append({
                "index": index,
                "canonical_product_id": canonical_product_id,
                "reason": "unknown_packaging_flags",
            })
            continue
        flag_names = ("tester", "refill", "gift_set", "mini")
        active_flags = [
            flag_names[position]
            for position, flag in enumerate(flag_tokens)
            if flag == "1"
        ]
        product_format = "+".join(active_flags) if active_flags else "standard"
        declared_variant_ids = item.get("variant_ids")
        declared_formats = item.get("formats")
        if (
            not isinstance(declared_variant_ids, Sequence)
            or isinstance(declared_variant_ids, (str, bytes))
            or not isinstance(declared_formats, Sequence)
            or isinstance(declared_formats, (str, bytes))
        ):
            uncomparable.append({
                "index": index,
                "canonical_product_id": canonical_product_id,
                "reason": "missing_declared_variant_metadata",
            })
            continue
        # Public search deduplicates formats by size, so a format row may
        # expose only one representative variant_id even when variant_ids
        # contains several canonical variants of that same size.
        declared_variant_sizes: dict[str, set[Decimal]] = {}
        for declared_format in declared_formats:
            if not isinstance(declared_format, Mapping):
                continue
            declared_size = declared_format.get("size_ml")
            if declared_size is None:
                continue
            try:
                parsed_size = Decimal(_decimal(declared_size, "format.size_ml"))
            except (ValueError, InvalidOperation):
                continue
            if parsed_size <= 0:
                continue
            format_variant_ids = declared_format.get("variant_ids")
            if not isinstance(format_variant_ids, Sequence) or isinstance(format_variant_ids, (str, bytes)):
                format_variant_ids = [declared_format.get("variant_id")]
            for format_variant_id in format_variant_ids:
                normalized_id = _optional_text(format_variant_id)
                if normalized_id:
                    declared_variant_sizes.setdefault(normalized_id, set()).add(parsed_size)
        declared_ids = {
            str(value).strip()
            for value in declared_variant_ids
            if value is not None and str(value).strip()
        }
        offers = item.get("offers", [])
        if not isinstance(offers, Sequence) or isinstance(offers, (str, bytes)):
            uncomparable.append({
                "index": index,
                "canonical_product_id": canonical_product_id,
                "reason": "invalid_offers_collection",
            })
            continue
        for offer_index, raw_offer in enumerate(offers):
            reason = None
            if not isinstance(raw_offer, Mapping):
                reason = "invalid_offer"
            else:
                size = raw_offer.get("size_ml")
                variant_id = _optional_text(raw_offer.get("variant_id"))
                try:
                    normalized_size = _decimal(size, "offer.size_ml")
                    if Decimal(normalized_size) <= 0:
                        raise ValueError("offer.size_ml must be greater than zero")
                    if not variant_id:
                        raise ValueError("offer.variant_id is missing")
                    if variant_id not in declared_ids:
                        raise ValueError("offer.variant_id is not declared by product result")
                    if variant_id not in declared_variant_sizes:
                        raise ValueError("offer.variant_id has no declared size mapping")
                    if normalized_size is None or Decimal(normalized_size) not in declared_variant_sizes[variant_id]:
                        raise ValueError("offer.size_ml conflicts with declared variant size")
                    normalized_offer = _offer(
                        raw_offer,
                        store=_required_text(raw_offer.get("store"), "offer.store"),
                        size_ml=normalized_size,
                    )
                except ValueError as exc:
                    reason = str(exc)
            if reason:
                uncomparable.append({
                    "index": index,
                    "offer_index": offer_index,
                    "canonical_product_id": canonical_product_id,
                    "reason": reason,
                })
                continue
            # The public catalog groups multiple canonical variant IDs
            # into one commercial format when their bottle size is identical.
            # Keep variant IDs as validation evidence, not as separate product
            # identities in the comparison snapshot.
            product_key = (
                brand,
                name,
                group_key,
                Decimal(normalized_size),
                product_format,
            )
            identity_sources.setdefault(product_key, set()).add(canonical_product_id)
            product = grouped.setdefault(product_key, {
                "brand": brand,
                "name": name,
                "concentration": concentration,
                "size_ml": size,
                "format": product_format,
                "offers": [],
            })
            product["offers"].append(normalized_offer)
    collided = {
        key for key, identities in identity_sources.items()
        if len(identities) > 1
    }
    for key in collided:
        uncomparable.append({
            "reason": "multiple_canonical_product_ids_for_comparison_identity",
            "canonical_product_ids": sorted(identity_sources[key]),
        })
    return {
        "results": [value for key, value in grouped.items() if key not in collided],
        "uncomparable": uncomparable,
    }


def adapt_legacy_matcher_results(
    records: Sequence[Mapping[str, Any]],
    match_results: Sequence[Mapping[str, Any] | None],
) -> dict[str, Any]:
    """Adapt raw legacy rows plus ProductMatcher outputs, never guessing misses.

    ProductMatcher returns canonical_name/product_identity/variant_id and the
    cleaned retailer row may include concentration, size, price and URL.
    A row without a confident canonical match, explicit concentration, or
    explicit size is reported as uncomparable instead of assigned a fake key.
    """
    if len(records) != len(match_results):
        raise ValueError("legacy records and match_results must have equal length")
    results: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    identity_sources: dict[tuple, set[str]] = {}
    uncomparable: list[dict[str, Any]] = []

    for index, (record, match) in enumerate(zip(records, match_results)):
        if not isinstance(record, Mapping):
            raise TypeError(f"legacy records[{index}] must be an object")
        if not isinstance(match, Mapping):
            uncomparable.append({"index": index, "reason": "no_canonical_match"})
            continue

        # ProductMatcher's legacy output is identity metadata, not proof by
        # itself. Preserve its exact canonical fields and refuse partial IDs.
        canonical_name = _optional_text(
            match.get("canonical_name") or match.get("name")
        )
        brand = _optional_text(
            match.get("canonical_brand")
            or match.get("brand")
            or record.get("canonical_brand")
            or record.get("brand")
            or record.get("manufacturer")
        )
        concentration = _optional_text(
            match.get("concentration") or record.get("concentration")
        )
        # A matcher result is not allowed to overwrite explicit source evidence.
        # Compare structured concentration and any concentration stated in the
        # retailer title against the canonical match before adapting the row.
        from product_matcher import normalize_concentration

        matched_concentration = normalize_concentration(match.get("concentration"))
        source_concentration = normalize_concentration(record.get("concentration"))
        concentration_conflict = bool(
            matched_concentration and source_concentration
            and matched_concentration != source_concentration
        )
        matched_size = match.get("size_ml")
        source_size = record.get("size_ml")
        size_conflict = False
        if matched_size is not None and source_size is not None:
            try:
                size_conflict = Decimal(_decimal(matched_size, "match.size_ml")) != Decimal(
                    _decimal(source_size, "record.size_ml")
                )
            except (ValueError, InvalidOperation):
                size_conflict = True
        if concentration_conflict or size_conflict:
            reasons = []
            if concentration_conflict:
                reasons.append("concentration")
            if size_conflict:
                reasons.append("size")
            uncomparable.append({
                "index": index,
                "reason": "matcher_source_metadata_conflict:" + ",".join(reasons),
            })
            continue

        size = matched_size if matched_size is not None else source_size
        product_identity = _optional_text(
            match.get("product_identity") or match.get("catalog_id")
        )
        variant_id = _optional_text(match.get("variant_id") or record.get("variant_id"))

        missing = [
            label for label, value in (
                ("canonical brand", brand),
                ("canonical name", canonical_name),
                ("concentration", concentration),
                ("explicit size", size),
                ("canonical product identity", product_identity),
                ("canonical variant identity", variant_id),
            ) if value is None
        ]
        if missing:
            uncomparable.append({
                "index": index,
                "reason": "missing_" + "_".join(missing).replace(" ", "_"),
            })
            continue

        store = _optional_text(record.get("store") or record.get("shop"))
        if not store:
            uncomparable.append({"index": index, "reason": "missing_store"})
            continue
        try:
            normalized_offer = _offer(
                record,
                store=store,
                size_ml=size,
                external_product_id=record.get("retailer_product_id"),
            )
        except ValueError as exc:
            uncomparable.append({"index": index, "reason": str(exc)})
            continue

        product_format = _legacy_format(record, match)
        try:
            normalized_size_key = Decimal(_decimal(size, "legacy.size_ml"))
            if normalized_size_key <= 0:
                raise ValueError("legacy.size_ml must be greater than zero")
        except ValueError as exc:
            uncomparable.append({"index": index, "reason": str(exc)})
            continue

        # ProductMatcher variant IDs identify database rows, not necessarily
        # distinct commercial formats. The catalog search groups same-size
        # variants together, so the legacy snapshot must use the same
        # comparison identity or duplicate product keys will be emitted.
        product_key = (
            brand,
            canonical_name,
            concentration,
            normalized_size_key,
            product_format,
        )
        identity_sources.setdefault(product_key, set()).add(product_identity)
        product = results.setdefault(product_key, {
            "brand": brand,
            "name": canonical_name,
            "concentration": concentration,
            "size_ml": size,
            "format": product_format,
            "offers": [],
        })
        product["offers"].append(normalized_offer)

    collided = {
        key for key, identities in identity_sources.items()
        if len(identities) > 1
    }
    for key in collided:
        uncomparable.append({
            "reason": "multiple_legacy_product_identities_for_comparison_identity",
            "product_identities": sorted(identity_sources[key]),
        })
    return {
        "results": [value for key, value in results.items() if key not in collided],
        "uncomparable": uncomparable,
    }


def adapt_next_engine_shadow_results(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt the existing Next Engine /next-engine/search-shadow response.

    Groups have canonical product and variant IDs but the current runtime
    serializer does not expose concentration, size, or shipping. Those fields
    remain explicitly unavailable, so this adapter reports the matched data as
    uncomparable until the runtime serializer supplies verified values.
    """
    if not isinstance(payload, Mapping):
        raise TypeError("Next Engine shadow payload must be a mapping")
    retailers = payload.get("retailers")
    if not isinstance(retailers, Sequence) or isinstance(retailers, (str, bytes)):
        raise ValueError("Next Engine shadow payload retailers must be a sequence")

    uncomparable: list[dict[str, Any]] = []
    products: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for retailer_index, retailer_result in enumerate(retailers):
        if not isinstance(retailer_result, Mapping):
            raise ValueError(f"retailers[{retailer_index}] must be an object")
        retailer = _required_text(
            retailer_result.get("retailer"),
            f"retailers[{retailer_index}].retailer",
        )
        groups = retailer_result.get("groups", [])
        if not isinstance(groups, Sequence) or isinstance(groups, (str, bytes)):
            raise ValueError(f"retailers[{retailer_index}].groups must be a sequence")
        for group_index, group in enumerate(groups):
            if not isinstance(group, Mapping):
                raise ValueError("Next Engine group must be an object")
            canonical_name = _optional_text(group.get("canonical_name"))
            canonical_brand = _optional_text(group.get("canonical_brand"))
            canonical_product_id = _optional_text(group.get("canonical_product_id"))
            canonical_variant_id = _optional_text(group.get("canonical_variant_id"))
            if not all((canonical_name, canonical_brand, canonical_product_id, canonical_variant_id)):
                uncomparable.append({
                    "retailer": retailer,
                    "group_index": group_index,
                    "reason": "missing_canonical_identity",
                })
                continue
            offers = group.get("offers", [])
            if not isinstance(offers, Sequence) or isinstance(offers, (str, bytes)):
                raise ValueError("Next Engine group offers must be a sequence")
            for offer in offers:
                if not isinstance(offer, Mapping):
                    raise ValueError("Next Engine offer must be an object")
                # The current serializer has no concentration/size/shipping,
                # so it cannot safely produce the Phase 11 comparison identity.
                if offer.get("size_ml") is None:
                    uncomparable.append({
                        "retailer": retailer,
                        "canonical_product_id": canonical_product_id,
                        "canonical_variant_id": canonical_variant_id,
                        "reason": "next_engine_serializer_missing_size_and_concentration",
                    })
                    continue
    return {"results": list(products.values()), "uncomparable": uncomparable}


def compare_captured_search_outputs(
    legacy_snapshot: Mapping[str, Any],
    catalog_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    """Call the existing Phase 11 comparator with already-captured snapshots."""
    from app.monitoring.shadow_compare import compare_search_snapshots

    legacy_clean = {"results": legacy_snapshot.get("results", [])}
    catalog_clean = {"results": catalog_snapshot.get("results", [])}
    comparison = compare_search_snapshots(legacy_clean, catalog_clean)
    legacy_uncomparable = list(legacy_snapshot.get("uncomparable", []))
    catalog_uncomparable = list(catalog_snapshot.get("uncomparable", []))
    comparison_complete = not legacy_uncomparable and not catalog_uncomparable
    # A perfect match among the subset of usable rows is not full parity when
    # either engine also returned rows that could not be compared safely.
    if not comparison_complete:
        comparison["exact_parity"] = None
    return {
        "comparison": comparison,
        "legacy_uncomparable": legacy_uncomparable,
        "catalog_uncomparable": catalog_uncomparable,
        "comparable": comparison_complete,
        "comparison_complete": comparison_complete,
        "side_effects": False,
    }
