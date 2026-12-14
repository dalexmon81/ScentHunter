"""Seed evidenced Tier A public Shopify identities; dry-run is read-only.

The allowlist is deliberately limited to names explicitly mentioned in
docs/scenthunter-catalog-arab.md and docs/scenthunter-orioudh-match.md.
Those documents do not enumerate all thirteen brands in the sample.
Only a GTIN supplied by the evidenced Perfumemarket connector is used.
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from sqlalchemy import JSON, bindparam, create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.catalog.catalog_arab import (
    expand_catalog, extract_fragrance_name, normalize_concentration, proposal_identity,
)
from app.catalog.normalization import (
    extract_size_from_text, extract_size_ml, normalize_brand, normalize_fragrance_name,
    normalize_gtin, normalize_text,
)
from app.db import database_url, make_engine
from app.models import (
    Brand, Fragrance, IngestionRaw, LegacyProductIdMap, LegacyVariantIdMap,
    ProductVariant, ProductVariantGtin, Store,
)
from app.models.catalog import BrandAlias, FragranceAlias
from scripts.catalog_arab_public_diagnosis import collect_public_proposals

ALLOWED_BRANDS = frozenset(map(normalize_brand, (
    "Fragrance World", "Paris Corner", "Maison Asrar", "Gulf Orchid",
    "Arabiyat Prestige", "French Avenue", "Khadlaj", "Afnan", "Rayhaan",
)))
NAMESPACE = uuid.UUID("f12f2c2b-4c1f-4f4e-9b14-67d59d4b7f21")
FLAGS = ("is_tester", "is_refill", "is_gift_set", "is_mini")


def _read_only_engine():
    url = make_url(database_url())
    if url.get_backend_name() == "postgresql":
        url = url.update_query_dict({"options": "-c default_transaction_read_only=on"})
        return create_engine(url, pool_pre_ping=True)
    if url.get_backend_name() == "sqlite":
        if url.database and url.database != ":memory:":
            url = make_url(f"sqlite:///file:{url.database}?mode=ro&uri=true")
        engine = create_engine(url, pool_pre_ping=True)

        @event.listens_for(engine, "connect")
        def _readonly_sqlite(dbapi, _record):
            dbapi.execute("PRAGMA query_only = ON")

        return engine
    raise RuntimeError("Unsupported database dialect")


def _cap(value):
    if isinstance(value, bool) or not re.fullmatch(r"[+-]?\d+", str(value)):
        raise argparse.ArgumentTypeError("cap must be an integer from 1 to 200")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("cap must be an integer from 1 to 200")
    if not 1 <= value <= 200:
        raise argparse.ArgumentTypeError("cap must be an integer from 1 to 200")
    return value


def _counts(session):
    counts = {
        name: session.scalar(select(func.count()).select_from(model))
        for name, model in (
            ("brands", Brand), ("fragrances", Fragrance),
            ("variants", ProductVariant),
        )
    }
    counts["pending"] = session.scalar(select(func.count()).select_from(IngestionRaw)
                                       .where(IngestionRaw.status == "pending"))
    return counts


def _proposal(store, payload):
    if not isinstance(payload, dict):
        return None, "invalid_payload"
    brand = payload.get("brand")
    title = payload.get("title") or payload.get("raw_name")
    if not isinstance(brand, str) or normalize_brand(brand) not in ALLOWED_BRANDS:
        return None, "brand_not_allowlisted"
    if not isinstance(title, str) or not title.strip():
        return None, "incomplete_identity"
    fragrance = payload.get("fragrance")
    if fragrance is not None:
        if not isinstance(fragrance, str) or not fragrance.strip():
            return None, "incomplete_identity"
        extracted = extract_fragrance_name(title, brand)
        if normalize_fragrance_name(fragrance) != normalize_fragrance_name(extracted):
            return None, "fragrance_metadata_conflict"
    url = payload.get("product_url") or payload.get("url")
    if not isinstance(url, str):
        return None, "missing_product_url"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None, "invalid_product_url"
    if store == "perfumemarket" and normalize_text(payload.get("product_type")) != "perfume":
        return None, "perfumemarket_missing_or_non_perfume_type"
    if payload.get("product_type") and normalize_text(payload["product_type"]) not in (
        "perfume", "fragrance", "perfumes", "parfum",
    ):
        return None, "unsupported_product_type"
    size = payload.get("size_ml")
    title_size = extract_size_from_text(title)
    volumes = re.findall(
        r"(?<!\w)(\d+(?:[.,]\d+)?)\s*(ml|cl|l|fl\s*oz|oz|millilit(?:er|re)s?)\b",
        title, re.I,
    )
    if len(volumes) > 1:
        return None, "ambiguous_title_size"
    if volumes and volumes[0][1].lower() == "ml":
        try:
            title_amount = Decimal(volumes[0][0].replace(",", "."))
            if title_amount != title_amount.to_integral_value():
                return None, "fractional_title_size"
        except InvalidOperation:
            return None, "incomplete_identity"
    if size is None:
        if len(volumes) != 1 or volumes[0][1].lower() != "ml" or not volumes[0][0].isdigit():
            return None, "missing_explicit_size_ml"
        size = int(volumes[0][0])
    else:
        try:
            size = extract_size_ml(size)
            if size is None or size > 1000:
                return None, "incomplete_identity"
            if title_size is not None and size != title_size:
                return None, "size_metadata_conflict"
        except (ValueError, TypeError, InvalidOperation):
            return None, "incomplete_identity"
    concentration = payload.get("concentration")
    title_conc = normalize_concentration(title)
    explicit_conc = normalize_concentration(concentration)
    if concentration and not explicit_conc:
        return None, "unknown_concentration"
    if title_conc and explicit_conc and title_conc != explicit_conc:
        return None, "concentration_metadata_conflict"
    gtin_fields = [payload.get(k) for k in ("gtin", "ean", "barcode", "barcode_number")
                   if payload.get(k) not in (None, "")]
    normalized_gtins = {normalize_gtin(g) for g in gtin_fields}
    if None in normalized_gtins:
        return None, "gtin_invalid"
    if len(normalized_gtins) > 1:
        return None, "gtin_metadata_conflict"
    if normalized_gtins and store != "perfumemarket":
        return None, "gtin_untrusted_retailer"
    prop = {
        "retailer": store, "vendor": brand, "title": title,
        "fragrance": fragrance, "concentration": concentration,
        "size_ml": size, "product_type": payload.get("product_type"),
        "gtin": next(iter(normalized_gtins), None), "url": url,
    }
    for field in (*FLAGS, "is_multi_pack"):
        if field in payload:
            prop[field] = payload[field]
    return prop, None


def _unique(mapping, key, value, label):
    if key in mapping and mapping[key] != value:
        raise RuntimeError(f"ambiguous {label}: {key!r}")
    mapping[key] = value


def _split_index(index):
    return (
        {key: next(iter(values)) for key, values in index.items() if len(values) == 1},
        {key for key, values in index.items() if len(values) > 1},
    )


def _catalog(session):
    brands = session.scalars(select(Brand)).all()
    fragrances = session.scalars(select(Fragrance)).all()
    variants = session.scalars(select(ProductVariant)).all()
    brand_keys, fragrance_keys = defaultdict(set), defaultdict(set)
    uncertain_brands, uncertain_fragrances = set(), set()
    for brand in brands:
        brand_keys[brand.id].update(filter(None, (
            normalize_brand(brand.name), normalize_brand(brand.normalized_name),
        )))
    for alias in session.scalars(select(BrandAlias).where(BrandAlias.verification_status != "rejected")):
        key = normalize_brand(alias.alias_text)
        if alias.verification_status != "verified" and key not in brand_keys[alias.brand_id]:
            uncertain_brands.add(key)
        brand_keys[alias.brand_id].add(key)
    for fragrance in fragrances:
        fragrance_keys[fragrance.id].add(normalize_fragrance_name(fragrance.name))
    for alias in session.scalars(select(FragranceAlias).where(FragranceAlias.verification_status != "rejected")):
        key = normalize_fragrance_name(alias.alias_text)
        if alias.verification_status != "verified" and key not in fragrance_keys[alias.fragrance_id]:
            uncertain_fragrances.add((alias.fragrance_id, key))
        fragrance_keys[alias.fragrance_id].add(key)
    brand_index, products, existing = defaultdict(set), defaultdict(set), defaultdict(set)
    variant_keys = {}
    for brand in brands:
        for key in brand_keys[brand.id]:
            brand_index[key].add(brand.id)
    by_id = {f.id: f for f in fragrances}
    for fragrance in fragrances:
        for b in brand_keys[fragrance.brand_id]:
            for f in fragrance_keys[fragrance.id]:
                products[(b, f)].add(fragrance.id)
    for variant in variants:
        fragrance = by_id[variant.fragrance_id]
        conc = normalize_concentration(variant.concentration)
        flags = tuple(getattr(variant, field) for field in FLAGS)
        keys = set()
        for b in brand_keys[fragrance.brand_id]:
            for f in fragrance_keys[fragrance.id]:
                key = (b, f, conc, variant.size_ml, *flags, False)
                keys.add(key)
                if conc and variant.size_ml and None not in flags:
                    existing[key].add(variant.id)
        variant_keys[variant.id] = keys
    owners = defaultdict(set)
    for variant in variants:
        if variant.gtin:
            owners[re.sub(r"[\s-]", "", variant.gtin).zfill(14)].add(variant.id)
    for row in session.scalars(select(ProductVariantGtin)):
        if row.normalized_gtin:
            owners[re.sub(r"[\s-]", "", row.normalized_gtin).zfill(14)].add(row.product_variant_id)
    uncertain_products = {
        (brand_key, key)
        for fragrance_id, key in uncertain_fragrances
        for brand_key in brand_keys[by_id[fragrance_id].brand_id]
    }
    brand_index, ambiguous_brands = _split_index(brand_index)
    products, ambiguous_products = _split_index(products)
    existing, ambiguous_variants = _split_index(existing)
    return (brand_index, products, existing, variant_keys, owners,
            uncertain_brands, uncertain_products,
            ambiguous_brands, ambiguous_products, ambiguous_variants)


def _plan(session, cap, public_data=None):
    before = _counts(session)
    (brands, products, existing, variant_keys, owners, uncertain_brands,
     uncertain_products, ambiguous_brands, ambiguous_products,
     ambiguous_variants) = _catalog(session)
    if public_data is None:
        staged = session.execute(
            select(Store.slug, IngestionRaw.raw_payload).join(Store, Store.id == IngestionRaw.store_id)
            .where(IngestionRaw.status == "pending").order_by(Store.slug, IngestionRaw.id)
        ).all()
        source, collection, by_retailer, by_brand = "staged_pending", {}, {}, {}
    else:
        proposals, collection = public_data
        staged, seen = [], {}
        retailer_counts, brands_count = {}, Counter()
        for retailer in ("orioudh", "perfumemarket"):
            rows = proposals[retailer]
            retailer_counts[retailer] = {"collected": len(rows), "unique": 0}
            ordered = sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))
            for row in ordered:
                if row.get("retailer") != retailer:
                    raise RuntimeError("public proposal retailer mismatch")
                url = row.get("url")
                identity = (retailer, url)
                if url and identity in seen:
                    if seen[identity] != row:
                        raise RuntimeError(f"conflicting public proposal URL: {url!r}")
                    continue
                if url:
                    seen[identity] = row
                retailer_counts[retailer]["unique"] += 1
                brands_count[str(row.get("vendor") or "?")] += 1
                staged.append((retailer, {
                    **row, "brand": row.get("vendor"), "product_url": url,
                }))
        source, by_retailer, by_brand = (
            "public_shopify", retailer_counts, dict(sorted(brands_count.items()))
        )
    props, rejected = [], Counter()
    gtin_identities, identity_gtins = defaultdict(set), defaultdict(set)
    identity_records = defaultdict(list)
    candidates = []
    normalized_proposals, matching_existing = {}, {}
    for store, payload in staged:
        prop, reason = _proposal(store.lower(), payload)
        if reason:
            rejected[reason] += 1
            continue
        key, record = proposal_identity(prop)
        if key is not None:
            if key[0] in uncertain_brands or key[:2] in uncertain_products:
                raise RuntimeError(f"unverified or ambiguous catalog alias: {key[:2]!r}")
            if key[0] in ambiguous_brands:
                raise RuntimeError(f"ambiguous brand: {key[0]!r}")
            if key[:2] in ambiguous_products:
                raise RuntimeError(f"ambiguous fragrance: {key[:2]!r}")
            if key in ambiguous_variants:
                raise RuntimeError(f"ambiguous variant: {key!r}")
            product_id = products.get(key[:2])
            grouping_key = (str(product_id) if product_id else
                            (str(brands.get(key[0], key[0])), key[1]), *key[2:])
            _unique(normalized_proposals, grouping_key, key, "staged normalized identity")
            if record["gtin"]:
                gtin_key = record["gtin"].zfill(14)
                gtin_identities[gtin_key].add(grouping_key)
                identity_gtins[grouping_key].add(gtin_key)
            identity_records[grouping_key].append(record)
            for variant_id, keys in variant_keys.items():
                for candidate in keys:
                    if (candidate[:2] == key[:2]
                        and (candidate[2] is None or candidate[2] == key[2])
                        and (candidate[3] is None or candidate[3] == key[3])
                        and all(a is None or a == b for a, b in zip(candidate[4:8], key[4:8]))
                        and candidate != key):
                        raise RuntimeError(f"ambiguous existing variant {variant_id}")
            candidates.append((prop, key, record, grouping_key))
        else:
            props.append(prop)

    conflict_gtins = {gtin for gtin, identities in gtin_identities.items()
                      if len(identities) > 1}
    conflict_reasons = {}
    for identity, gtins in identity_gtins.items():
        if gtins & conflict_gtins:
            conflict_reasons[identity] = "gtin_conflict"
        elif len(gtins) > 1:
            conflict_reasons[identity] = "identity_multiple_gtins"

    for prop, key, record, grouping_key in candidates:
        if grouping_key in conflict_reasons:
            continue
        if record["gtin"]:
            # Equivalent GTIN-8/12/13/14 spellings are one identifier. Keep
            # an actually observed spelling, not an invented padded value.
            observed = sorted(
                (r["gtin"] for r in identity_records[grouping_key] if r["gtin"]),
                key=lambda value: (len(value), value),
            )
            prop = {**prop, "gtin": observed[0]}
            for owner in owners.get(record["gtin"].zfill(14), ()):
                if key not in variant_keys.get(owner, set()):
                    raise RuntimeError(f"GTIN collision with existing variant: {record['gtin']}")
            matched = existing.get(key)
            if matched:
                for gtin, ids in owners.items():
                    if matched in ids and gtin != record["gtin"].zfill(14):
                        raise RuntimeError("existing identity has a different GTIN")
        if key in existing:
            matching_existing[key] = str(existing[key])
        props.append(prop)
    index = {key: str(value) for key, value in products.items()}
    index.update(matching_existing)
    result = expand_catalog(props, index, max_batch=cap)
    for identity, reason in conflict_reasons.items():
        records = identity_records[identity]
        base = records[0]
        retailers = sorted({r["retailer"] for r in records if r["retailer"]})
        examples = [r["title"] for r in records[:3]]
        result["review_queue"].append({
            **base, "count": len(records), "retailers": retailers,
            "gtins": sorted({r["gtin"] for r in records if r["gtin"]}),
            "examples": examples,
            "source_urls": sorted({r["url"] for r in records if r["url"]}),
            "reason": reason,
        })
        result["identity_outcomes"].append({
            "identity_key": list(normalized_proposals[identity]),
            "outcome": "review_and_rejected", "reason": reason,
            "retailers": retailers, "count": len(records), "examples": examples,
        })
        result["rejected"][reason] = result["rejected"].get(reason, 0) + 1
    result["review_queue"].sort(key=lambda entry: (
        -entry["count"], entry["brand"], entry["fragrance"],
    ))
    result["counts"]["identities"] += len(conflict_reasons)
    result["counts"]["review"] += len(conflict_reasons)
    for reason, count in rejected.items():
        result["rejected"][reason] = result["rejected"].get(reason, 0) + count
    result["counts"]["proposals"] = len(staged)
    result["counts"]["cap"] = cap
    result["source"] = source
    result["collection"] = collection
    result["proposals_by_retailer"] = by_retailer
    result["proposals_by_brand"] = by_brand
    result["before"] = before
    result["after"] = dict(before)
    result["applied"] = False
    return result, brands, products


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "-", normalize_text(value)).strip("-")


def _stable(kind, source_id):
    return uuid.uuid5(NAMESPACE, f"{kind}:{source_id}")


def _apply(session, report, brands, products):
    if any(report["rejected"].get(k) for k in ("gtin_conflict", "identity_multiple_gtins")):
        raise RuntimeError("conflicting staged GTIN identities")
    product_rows = {}
    for product in report["additions"]["products"]:
        name = product["brand_name"]
        brand_key = normalize_brand(name)
        brand_id = brands.get(brand_key)
        if brand_id is None:
            brand = Brand(name=name, slug=_slug(name), normalized_name=normalize_text(name))
            session.add(brand)
            session.flush()
            brand_id = brand.id
            brands[brand_key] = brand_id
        pid = product["product_id"]
        fragrance = Fragrance(id=_stable("fragrance", pid), brand_id=brand_id,
                               name=product["canonical_name"], slug=_slug(product["canonical_name"]))
        session.add(fragrance)
        session.flush()
        session.add(LegacyProductIdMap(legacy_product_id=pid, fragrance_id=fragrance.id))
        product_rows[pid] = fragrance
    for variant in report["additions"]["variants"]:
        pid = variant["product_id"]
        fragrance = product_rows.get(pid) or session.get(Fragrance, uuid.UUID(pid))
        source_id = variant["variant_id"]
        gtin = next(iter(variant["gtins"]), None)
        key = "|".join((normalize_text(fragrance.brand.name), normalize_text(fragrance.name),
                        normalize_text(variant["concentration"]), str(variant["size_ml"]),
                        "False", "False", "False", source_id))[:320]
        row = ProductVariant(
            id=_stable("variant", source_id), fragrance_id=fragrance.id,
            concentration=variant["concentration"], size_ml=variant["size_ml"],
            gtin=gtin, canonical_key=key, **{field: False for field in FLAGS},
        )
        session.add(row)
        session.flush()
        session.add(LegacyVariantIdMap(legacy_variant_id=source_id, product_variant_id=row.id))
        if gtin:
            session.add(ProductVariantGtin(
                product_variant_id=row.id, gtin=gtin, normalized_gtin=gtin,
                source="catalog_tier_a_seed", verification_status="pending", is_primary=True,
                evidence={"source_urls": variant["source_urls"], "note": variant["evidence_note"]},
            ))
    session.flush()
    report["after"] = _counts(session)
    report["applied"] = True
    session.execute(text(
        "INSERT INTO automation_ledger (kind, detail) VALUES (:kind, :detail)"
    ).bindparams(bindparam("detail", type_=JSON)),
        {"kind": "catalog_tier_a_seed", "detail": report})


def run(engine, *, cap=200, apply=False, public_data=None):
    cap = _cap(cap)
    if public_data is None:
        public_data = collect_public_proposals()
    if apply:
        _, collection = public_data
        if any(collection.get(retailer, {}).get("complete") is not True
               for retailer in ("orioudh", "perfumemarket")):
            raise RuntimeError("cannot apply incomplete public Shopify collection")
    with engine.connect() as connection:
        dialect = connection.dialect.name
        if not apply:
            if dialect == "postgresql":
                connection = connection.execution_options(isolation_level="REPEATABLE READ")
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                if str(connection.exec_driver_sql(
                    "SHOW transaction_read_only"
                ).scalar()).lower() not in ("on", "true", "1"):
                    raise RuntimeError("read-only mode not enforced")
            elif dialect == "sqlite":
                if connection.exec_driver_sql("PRAGMA query_only").scalar() != 1:
                    raise RuntimeError("read-only mode not enforced")
            else:
                raise RuntimeError("unsupported database dialect")
            with Session(bind=connection) as session:
                return _plan(session, cap, public_data)[0]
        if dialect == "postgresql":
            connection.exec_driver_sql(
                "LOCK TABLE brands, fragrances, product_variants, product_variant_gtins, "
                "legacy_product_id_map, legacy_variant_id_map, brand_aliases, fragrance_aliases "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
            connection.exec_driver_sql("LOCK TABLE stores, ingestion_raw IN SHARE MODE")
        elif dialect == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            raise RuntimeError("unsupported database dialect")
        try:
            with Session(bind=connection) as session:
                result, brands, products = _plan(session, cap, public_data)
                _apply(session, result, brands, products)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cap", type=_cap, default=200)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    public_data = collect_public_proposals()
    engine = make_engine() if args.apply else _read_only_engine()
    try:
        print(json.dumps(run(engine, cap=args.cap, apply=args.apply,
                             public_data=public_data), ensure_ascii=False))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
