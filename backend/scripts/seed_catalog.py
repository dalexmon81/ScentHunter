"""Import canonical identities and explicitly declared variants only.

Products without known variants are retained as fragrance identities. No
variant is inferred, no retailer offer is imported, and the source/legacy
catalog databases are never modified. Dry-run is the default.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import uuid
from pathlib import Path

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))
from app.db import make_engine
from app.models import Brand, Fragrance, ProductVariant, ProductVariantGtin, Store, LegacyProductIdMap, LegacyVariantIdMap
from scenthunter_next_engine.catalog_repository import merge_supplemental_catalog
try:
    from app.catalog.seed_incremental import (
        PRODUCT_HASHES_KEY,
        STATE_KEY,
        catalog_fingerprint,
        decide_skip,
        parse_state_value,
        plan_incremental,
        progress_line,
        state_table_ddl,
        state_upsert_params,
        state_upsert_statement,
    )
except Exception:  # pragma: no cover - seed must never break on the optimiser
    PRODUCT_HASHES_KEY = STATE_KEY = None
    catalog_fingerprint = decide_skip = plan_incremental = progress_line = parse_state_value = None
    state_table_ddl = state_upsert_params = state_upsert_statement = None


def _seed_state_get(session, key):
    try:
        row = session.execute(
            text("SELECT value FROM automation_state WHERE key = :key"), {"key": key}
        ).scalar()
    except Exception:
        return None
    if parse_state_value is not None:
        parsed = parse_state_value(row)
        if parsed is None and row is not None:
            print("SEED_STATE_WARNING", file=sys.stderr)
        return parsed
    if row is None:
        return None
    try:
        return json.loads(row) if isinstance(row, str) else row
    except (TypeError, ValueError):
        return None


def _seed_state_set(session, key, value) -> None:
    # Portable PG/SQLite: no now() (absent on SQLite) and no CAST AS JSON
    # off PostgreSQL (SQLite coerces the JSON text to 0). The timestamp is
    # computed in Python and bound as a parameter.
    try:
        dialect = session.get_bind().dialect.name
    except Exception:
        dialect = "postgresql"
    session.execute(text(state_table_ddl(dialect)))
    session.execute(
        text(state_upsert_statement(dialect)),
        state_upsert_params(key, value),
    )

NAMESPACE = uuid.UUID("f12f2c2b-4c1f-4f4e-9b14-67d59d4b7f21")

# Retailer activation remains explicit. The pilot may opt into Bplatz and/or
# Notino; no other retailer is touched by this seed script.
BPLATZ_STORE = {
    "name": "Bplatz",
    "slug": "bplatz",
    "domain": "bplatz.de",
    "country": "DE",
    "currency": "EUR",
    "status": "active",
}

NOTINO_STORE = {
    "name": "Notino.fr",
    "slug": "notino-fr",
    "domain": "notino.fr",
    "country": "FR",
    "currency": "EUR",
    "status": "active",
}

LEGACY_RETAILER_STORES = {
    "deloox": {
        "name": "Deloox.be", "slug": "deloox-be", "domain": "www.deloox.be",
        "country": "BE", "currency": "EUR", "status": "active",
    },
    "sabina": {
        "name": "Sabina", "slug": "sabina-es", "domain": "www.sabina.com",
        "country": "ES", "currency": "EUR", "status": "active",
    },
    "easycosmetic": {
        "name": "Easycosmetic.de", "slug": "easycosmetic-de", "domain": "www.easycosmetic.de",
        "country": "DE", "currency": "EUR", "status": "active",
    },
    "parfumzentrum": {
        "name": "Parfum-Zentrum.de", "slug": "parfumzentrum-de", "domain": "www.parfum-zentrum.de",
        "country": "DE", "currency": "EUR", "status": "active",
    },
}


def norm(value: str):
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def normalize_brand(value: str) -> str:
    """Normalize brand names consistently without depending on optional app modules."""
    normalized = norm(str(value).replace("&", " and "))
    return {"dior": "christian dior", "christian dior": "christian dior",
            "nishane": "nishane istanbul", "nishane istanbul": "nishane istanbul"}.get(
                normalized, normalized
            )


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(value)).strip("-")


def stable_id(kind: str, source_id: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}:{source_id}")


def _normalize_gtin(value: object) -> str:
    """Normalize a GTIN and verify its GS1 check digit."""
    raw = str(value or "").strip()
    if not re.fullmatch(r"[0-9\s-]+", raw):
        raise ValueError(f"invalid GTIN characters: {raw!r}")
    digits = re.sub(r"[\s-]", "", raw)
    if len(digits) not in {8, 12, 13, 14}:
        raise ValueError(f"invalid GTIN length: {raw!r}")
    body = [int(char) for char in digits[:-1]]
    weighted_sum = sum(
        digit * (3 if offset % 2 == 0 else 1)
        for offset, digit in enumerate(reversed(body))
    )
    expected = (10 - weighted_sum % 10) % 10
    if expected != int(digits[-1]):
        raise ValueError(f"invalid GTIN check digit: {raw!r}")
    return digits


def extract_variant_gtin(variant: dict) -> str | None:
    """Extract GTIN/EAN/barcode fields while rejecting conflicting identities.

    Retailer-specific product IDs are deliberately not inspected here. The
    original field names and values remain available in the evidence payload.
    """
    values: list[object] = []
    for field in ("gtin", "ean", "barcode", "barcode_number"):
        value = variant.get(field)
        if value not in (None, ""):
            values.append(value)
    plural = variant.get("gtins", [])
    if plural in (None, ""):
        plural = []
    if not isinstance(plural, list):
        raise ValueError("gtins must be a list")
    values.extend(value for value in plural if value not in (None, ""))
    normalized = {_normalize_gtin(value) for value in values}
    if len(normalized) > 1:
        raise ValueError("multiple GTINs supplied but ProductVariant stores one GTIN")
    return next(iter(normalized), None)


FORMAT_FLAG_FIELDS = ("is_tester", "is_refill", "is_gift_set", "is_mini")


def variant_format_flags(variant: dict) -> dict[str, bool]:
    """Return explicit sellable-format flags for a seed variant.

    Seed variants are regular bottles unless a flag says otherwise: the
    canonical key built in main() already treats an absent flag as False.
    Persisting None instead made almost every seeded variant unmatchable
    by the deterministic database matcher, which requires the variant
    format to be explicitly regular (identity flags are False for a
    normal retailer title, and None is not False). Azzaro The Most
    Wanted Sabina re-fetch, 2026-12-11: both pages fell through to the
    legacy matcher and stopped at canonical_concentration_conflict.
    """
    flags: dict[str, bool] = {}
    for field in FORMAT_FLAG_FIELDS:
        value = variant.get(field)
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{field} must be a boolean when supplied: {value!r}")
        flags[field] = bool(value)
    return flags


def reconcile_variant_format_flags(variant_row, variant: dict, source_id: str) -> None:
    """Fill missing format flags on an existing seeded variant.

    Only NULLs are filled (with the seed value, or False when the seed
    omits the flag), so re-running the seed at deploy time backfills
    variants created before flags were persisted. A non-NULL value is
    never overwritten by an absent seed flag; an explicit seed value
    that contradicts the stored one still stops the seed.
    """
    flags = variant_format_flags(variant)
    for field in FORMAT_FLAG_FIELDS:
        existing = getattr(variant_row, field)
        if existing is None:
            setattr(variant_row, field, flags[field])
        elif variant.get(field) is not None and existing != flags[field]:
            raise RuntimeError(
                f"Legacy variant ID {source_id} has conflicting {field} metadata."
            )


def get_or_create_brand(session: Session, normalized_name: str, name: str) -> Brand:
    """Resolve an existing brand by either canonical name or unique slug.

    Legacy seed data can contain a display-name normalization that differs
    from the current normalizer while retaining the same stable slug. Reuse
    that row instead of attempting a second insert that violates uq_brands_slug.
    If the two identifiers point to different rows, stop for manual review.
    """
    normalized_match = session.scalar(
        select(Brand).where(Brand.normalized_name == normalized_name)
    )
    slug_match = session.scalar(
        select(Brand).where(Brand.slug == slugify(name))
    )
    if (
        normalized_match is not None
        and slug_match is not None
        and normalized_match.id != slug_match.id
    ):
        raise RuntimeError(
            f"Brand identity conflict for {name!r}: normalized name and slug "
            "resolve to different existing rows."
        )

    existing = normalized_match or slug_match
    if existing is not None:
        return existing

    brand = Brand(
        id=stable_id("brand", normalized_name),
        name=name,
        slug=slugify(name),
        normalized_name=normalized_name,
    )
    session.add(brand)
    return brand


def validate_catalog(raw: dict) -> tuple[list[dict], dict[str, list[dict]], list[str]]:
    products = raw.get("products")
    variants = raw.get("variants")
    if not isinstance(products, list) or not isinstance(variants, list):
        raise SystemExit("STOP: catalog must contain products[] and variants[]")

    blocked: list[str] = []
    product_ids: set[str] = set()
    by_product: dict[str, list[dict]] = {}
    variant_ids: set[str] = set()
    gtin_owners: dict[str, str] = {}

    for index, row in enumerate(products):
        if not isinstance(row, dict):
            blocked.append(f"products[{index}]: row is not an object")
            continue
        pid = str(row.get("product_id") or "").strip()
        if not pid:
            blocked.append(f"products[{index}]: missing product_id")
            continue
        if pid in product_ids:
            blocked.append(f"{pid}: duplicate product_id")
        product_ids.add(pid)
        if not str(row.get("brand_name") or "").strip():
            blocked.append(f"{pid}: missing brand_name")
        if not str(row.get("canonical_name") or "").strip():
            blocked.append(f"{pid}: missing canonical_name")

    for index, row in enumerate(variants):
        if not isinstance(row, dict):
            blocked.append(f"variants[{index}]: row is not an object")
            continue
        pid = str(row.get("product_id") or "").strip()
        source_id = str(row.get("variant_id") or "").strip()
        if not pid or pid not in product_ids:
            blocked.append(f"variants[{index}]: missing or unknown product_id {pid!r}")
            continue
        if not source_id:
            blocked.append(f"variants[{index}]: missing variant_id")
            continue
        if source_id in variant_ids:
            blocked.append(f"{source_id}: duplicate variant_id")
            continue
        variant_ids.add(source_id)
        size = row.get("size_ml")
        if size not in (None, ""):
            try:
                numeric_size = int(size)
                if numeric_size <= 0 or str(numeric_size) != str(size).strip():
                    raise ValueError
            except (TypeError, ValueError):
                blocked.append(f"{source_id}: invalid size_ml {size!r}")
                continue
        try:
            gtin = extract_variant_gtin(row)
        except ValueError as exc:
            blocked.append(f"{source_id}: {exc}")
            continue
        if gtin:
            previous = gtin_owners.get(gtin)
            if previous and previous != source_id:
                blocked.append(f"{source_id}: GTIN {gtin} is already assigned to {previous}")
                continue
            gtin_owners[gtin] = source_id
        by_product.setdefault(pid, []).append(row)

    return products, by_product, blocked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(ROOT / "backend" / "product_catalog.json"))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write canonical identities to the configured isolated catalog after reviewing dry-run",
    )
    parser.add_argument(
        "--seed-bplatz-store",
        action="store_true",
        help="explicitly create or activate the Bplatz store row for the dedicated Bplatz integration test",
    )
    parser.add_argument(
        "--seed-notino-store",
        action="store_true",
        help="explicitly create or activate the Notino.fr store row for the authorized feed connector",
    )
    parser.add_argument("--seed-deloox-store", action="store_true", help="explicitly seed Deloox.be for catalog-first ingestion")
    parser.add_argument("--seed-sabina-store", action="store_true", help="explicitly seed Sabina for catalog-first ingestion")
    parser.add_argument("--seed-easycosmetic-store", action="store_true", help="explicitly seed Easycosmetic.de for catalog-first ingestion")
    parser.add_argument("--seed-parfumzentrum-store", action="store_true", help="explicitly seed Parfum-Zentrum.de for catalog-first ingestion")
    parser.add_argument(
        "--skip-if-unchanged",
        action="store_true",
        help="deploy speed: skip the catalog walk when the fingerprint matches the last successful seed, otherwise process only changed products; store seeding still runs. Without this flag the seed is a full walk/reconcile",
    )
    args = parser.parse_args()

    catalog_path = Path(args.catalog).expanduser().resolve()
    with catalog_path.open(encoding="utf-8") as handle:
        raw = json.load(handle)
    raw = merge_supplemental_catalog(raw, catalog_path)

    products, by_product, blocked = validate_catalog(raw)
    if blocked:
        print(json.dumps({
            "status": "blocked",
            "blocked_count": len(blocked),
            "examples": blocked[:25],
            "source_modified": False,
            "database_written": False,
        }, ensure_ascii=False, indent=2))
        return 2

    names: dict[str, str] = {}
    for row in products:
        names.setdefault(normalize_brand(str(row["brand_name"])), str(row["brand_name"]).strip())

    products_without_variants = [
        str(row["product_id"]).strip()
        for row in products
        if not by_product.get(str(row["product_id"]).strip())
    ]
    variant_count = sum(
        len(by_product.get(str(row["product_id"]).strip(), []))
        for row in products
    )
    source_brands = raw.get("brands") if isinstance(raw.get("brands"), list) else []
    report = {
        "status": "validated",
        "source_brand_records": len(source_brands),
        "brands": len(names),
        "fragrances": len(products),
        "variants": variant_count,
        "products_without_variants": len(products_without_variants),
        "products_without_variants_examples": products_without_variants[:25],
        "offers_imported": 0,
        "stores_to_seed": (
            ([BPLATZ_STORE.copy()] if args.seed_bplatz_store else [])
            + ([NOTINO_STORE.copy()] if args.seed_notino_store else [])
            + ([LEGACY_RETAILER_STORES["deloox"].copy()] if args.seed_deloox_store else [])
            + ([LEGACY_RETAILER_STORES["sabina"].copy()] if args.seed_sabina_store else [])
            + ([LEGACY_RETAILER_STORES["easycosmetic"].copy()] if args.seed_easycosmetic_store else [])
            + ([LEGACY_RETAILER_STORES["parfumzentrum"].copy()] if args.seed_parfumzentrum_store else [])
        ),
        "database_written": False,
        "source_modified": False,
    }
    if not args.apply:
        report["next_step"] = "review report, then rerun with --apply"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    store_flags = {
        "bplatz": args.seed_bplatz_store,
        "notino": args.seed_notino_store,
        "deloox": args.seed_deloox_store,
        "sabina": args.seed_sabina_store,
        "easycosmetic": args.seed_easycosmetic_store,
        "parfumzentrum": args.seed_parfumzentrum_store,
    }
    fingerprint = catalog_fingerprint(raw, store_flags) if catalog_fingerprint else None
    seed_started = time.monotonic()
    engine = make_engine()
    try:
        previous_fingerprint = None
        previous_hashes = None
        if fingerprint and STATE_KEY:
            with Session(engine) as session:
                previous_fingerprint = _seed_state_get(session, STATE_KEY)
                previous_hashes = _seed_state_get(session, PRODUCT_HASHES_KEY)
        skip_catalog = bool(
            args.skip_if_unchanged and fingerprint
            and decide_skip(previous_fingerprint, fingerprint)
        )
        plan = plan_incremental(products, by_product, previous_hashes) if plan_incremental else None
        # Incremental filtering is opt-in with --skip-if-unchanged (the
        # deploy path). Without it the seed keeps main behaviour exactly:
        # a full walk that also backfills/reconciles existing rows (e.g.
        # NULL format flags) even when the catalog itself is unchanged.
        changed_ids = (
            set(plan["changed"]) if plan and args.skip_if_unchanged else None
        )
        print(
            f"SEED_PLAN skip_catalog={skip_catalog} "
            f"changed={len(plan['changed']) if plan else len(products)} "
            f"unchanged={len(plan['unchanged']) if plan else 0} "
            f"removed={len(plan['removed']) if plan else 0}",
            # Progress goes to stderr: stdout must stay the pure JSON report.
            file=sys.stderr, flush=True,
        )
        if skip_catalog:
            report["seed_skipped_unchanged"] = True
        else:
            with Session(engine) as session, session.begin():
                brand_rows = {}
                for key, name in names.items():
                    brand_rows[key] = get_or_create_brand(session, key, name)
                session.flush()

                total_products = len(products)
                for index, product in enumerate(products, start=1):
                    pid = str(product["product_id"]).strip()
                    if changed_ids is not None and pid not in changed_ids:
                        continue
                    if index == 1 or index % 25 == 0 or index == total_products:
                        print(progress_line("products", index, total_products, time.monotonic() - seed_started) if progress_line else f"SEED_PROGRESS {index}/{total_products}", file=sys.stderr, flush=True)
                    brand = brand_rows[normalize_brand(str(product["brand_name"]))]
                    name = str(product["canonical_name"]).strip()
                    fragrance = session.scalar(select(Fragrance).where(
                        Fragrance.brand_id == brand.id,
                        Fragrance.slug == slugify(name),
                    ))
                    if fragrance is None:
                        fragrance = Fragrance(
                            id=stable_id("fragrance", pid),
                            brand_id=brand.id,
                            name=name,
                            slug=slugify(name),
                            gender=product.get("gender"),
                            family=product.get("family_name"),
                            description=product.get("description"),
                            image_url=product.get("canonical_image"),
                        )
                        session.add(fragrance)
                    session.flush()

                    product_map = session.get(LegacyProductIdMap, pid)
                    if product_map is None:
                        session.add(LegacyProductIdMap(legacy_product_id=pid, fragrance_id=fragrance.id))
                    elif product_map.fragrance_id != fragrance.id:
                        raise RuntimeError(f"Legacy product ID {pid} is already mapped to a different fragrance UUID.")

                    for variant in by_product.get(pid, []):
                        source_id = str(variant["variant_id"]).strip()
                        concentration = variant.get("concentration") or product.get("concentration")
                        size = variant.get("size_ml")
                        key = "|".join((
                            normalize_brand(str(product["brand_name"])),
                            norm(name),
                            norm(str(concentration or "")),
                            str(size or ""),
                            str(bool(variant.get("is_tester", False))),
                            str(bool(variant.get("is_refill", False))),
                            str(bool(variant.get("is_gift_set", False))),
                            source_id,
                        ))
                        gtin = extract_variant_gtin(variant)
                        variant_id = stable_id("variant", source_id)
                        if gtin:
                            duplicate_gtin = session.scalar(select(ProductVariant).where(
                                ProductVariant.gtin == gtin,
                                ProductVariant.id != variant_id,
                            ))
                            if duplicate_gtin is not None:
                                raise RuntimeError(
                                    f"GTIN {gtin} is already assigned to another canonical variant."
                                )
                        variant_row = session.get(ProductVariant, variant_id)
                        if variant_row is None:
                            variant_row = ProductVariant(
                                id=variant_id,
                                fragrance_id=fragrance.id,
                                concentration=concentration,
                                size_ml=int(size) if size not in (None, "") else None,
                                **variant_format_flags(variant),
                                gtin=gtin,
                                canonical_key=str(variant.get("canonical_key") or key[:320]),
                            )
                            session.add(variant_row)
                            session.flush()
                        elif variant_row.fragrance_id != fragrance.id:
                            raise RuntimeError(f"Legacy variant ID {source_id} resolves to a variant of another fragrance.")
                        else:
                            if gtin:
                                if variant_row.gtin not in (None, gtin):
                                    raise RuntimeError(
                                        f"Legacy variant ID {source_id} already has a different GTIN."
                                    )
                                variant_row.gtin = gtin
                            reconcile_variant_format_flags(
                                variant_row, variant, source_id
                            )

                        if gtin:
                            evidence = session.scalar(select(ProductVariantGtin).where(
                                ProductVariantGtin.product_variant_id == variant_row.id,
                                ProductVariantGtin.normalized_gtin == gtin,
                            ))
                            if evidence is None:
                                session.add(ProductVariantGtin(
                                    product_variant_id=variant_row.id,
                                    gtin=gtin,
                                    normalized_gtin=gtin,
                                    market=variant.get("market"),
                                    source="backend/product_catalog.json",
                                    verification_status="pending",
                                    is_primary=True,
                                    evidence={
                                        "source_file": str(catalog_path),
                                        "source_variant_id": source_id,
                                        "source_fields": {
                                            key: variant.get(key)
                                            for key in ("gtin", "gtins", "ean", "barcode", "barcode_number")
                                            if variant.get(key) not in (None, "", [])
                                        },
                                        "checksum_valid": True,
                                        "verification_note": "Catalog import validates format and checksum only; it does not verify product ownership.",
                                    },
                                ))

                        variant_map = session.get(LegacyVariantIdMap, source_id)
                        if variant_map is None:
                            session.add(LegacyVariantIdMap(
                                legacy_variant_id=source_id,
                                product_variant_id=variant_row.id,
                            ))
                        elif variant_map.product_variant_id != variant_row.id:
                            raise RuntimeError(f"Legacy variant ID {source_id} is already mapped to a different variant UUID.")

        if fingerprint and STATE_KEY and not skip_catalog:
            with Session(engine) as session, session.begin():
                _seed_state_set(session, STATE_KEY, fingerprint)
                if plan:
                    _seed_state_set(session, PRODUCT_HASHES_KEY, plan["hashes"])
            print(progress_line("catalog-done", len(products), len(products), time.monotonic() - seed_started) if progress_line else "SEED_PROGRESS catalog-done", file=sys.stderr, flush=True)

        # Retailer activation is opt-in. Canonical catalog seeding must not
        # silently activate Bplatz (or any other store) in staging.
        stores_to_seed = []
        if args.seed_bplatz_store:
            stores_to_seed.append(BPLATZ_STORE)
        if args.seed_notino_store:
            stores_to_seed.append(NOTINO_STORE)
        if args.seed_deloox_store:
            stores_to_seed.append(LEGACY_RETAILER_STORES["deloox"])
        if args.seed_sabina_store:
            stores_to_seed.append(LEGACY_RETAILER_STORES["sabina"])
        if args.seed_easycosmetic_store:
            stores_to_seed.append(LEGACY_RETAILER_STORES["easycosmetic"])
        if args.seed_parfumzentrum_store:
            stores_to_seed.append(LEGACY_RETAILER_STORES["parfumzentrum"])
        skipped_stores = []
        if stores_to_seed:
            with Session(engine) as session, session.begin():
                for store_config in stores_to_seed:
                    store = session.scalar(
                        select(Store).where(Store.slug == store_config["slug"])
                    )
                    if store is None:
                        session.add(Store(**store_config))
                    else:
                        # A deployment seed must never reactivate a quarantined
                        # connector or overwrite its operator-managed metadata.
                        # Skipping the store instead of failing keeps one
                        # quarantined connector from failing the whole deploy
                        # (and the catalog seed for every other store). The
                        # quarantine stays in place until an operator
                        # reinstates the store explicitly with
                        # reinstate_connector(confirmed=True), after verifying
                        # the connector works again.
                        if store.status != "active":
                            skipped_stores.append({
                                "slug": store.slug,
                                "status": store.status,
                                "reason": "refusing automatic reactivation",
                            })
                            print(
                                f"WARNING: skipping store {store.slug!r} with "
                                f"status={store.status!r}; refusing automatic "
                                "reactivation. Reinstate it explicitly with "
                                "reinstate_connector(confirmed=True) after "
                                "verifying the connector.",
                                file=sys.stderr,
                            )
                            continue
                        mismatches = {
                            field: {"existing": getattr(store, field), "expected": value}
                            for field, value in store_config.items()
                            if field != "status" and getattr(store, field) != value
                        }
                        if mismatches:
                            raise RuntimeError(
                                f"Store {store.slug!r} metadata mismatch; refusing overwrite: "
                                + json.dumps(mismatches, ensure_ascii=False, default=str)
                            )

        inspector = inspect(engine)
        expected_tables = {
            "brands", "fragrances", "product_variants", "stores",
            "offers", "price_history", "match_audit", "ingestion_runs",
            "ingestion_raw", "legacy_product_id_map", "legacy_variant_id_map",
            "product_variant_gtins",
        }
        actual_tables = set(inspector.get_table_names())
        if not expected_tables.issubset(actual_tables):
            raise RuntimeError(
                f"Catalog schema incomplete: missing {sorted(expected_tables - actual_tables)}"
            )
        with engine.connect() as connection:
            invalid_active_offers = connection.execute(text(
                "SELECT COUNT(*) FROM offers WHERE status = 'active' AND "
                "(price IS NULL OR url IS NULL OR length(trim(url)) = 0 OR availability IS NULL)"
            )).scalar_one()
            counts = {
                table: connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
                for table in sorted(expected_tables)
            }
        if invalid_active_offers:
            raise RuntimeError(
                f"Found {invalid_active_offers} active offers with missing price/url/availability"
            )
        report.update({
            "status": "seeded",
            "tables": sorted(expected_tables),
            "database_counts": counts,
            "invalid_active_offers": invalid_active_offers,
            "database_written": True,
            "stores_seeded": [
                store["slug"] for store in stores_to_seed
                if store["slug"] not in {skipped["slug"] for skipped in skipped_stores}
            ],
            "stores_skipped": skipped_stores,
        })
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
