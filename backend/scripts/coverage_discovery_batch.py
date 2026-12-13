"""Coverage holes + systematic discovery batch (manual, controlled).

Why this exists (2026-12-11): the catalog holds ~548 variants but only
18 had a publishable offer from the fixed retailers (Sabina,
Parfumzentrum, Easycosmetic); 530 were at zero and 30 hole cells sat
on 17 variants. Daily discovery never targeted them: it only runs the
operator-approved queries from SCENTHUNTER_DISCOVERY_QUERIES_<RETAILER>
env vars, the same handful every day, with no catalog-driven rotation
and no ledger of what was already searched.

This script is the first, measured block. It reuses the proven
synchronous fetch path (handle_legacy_fetch) outside the queue, in
small batches, one retailer at a time:

- ``diagnose`` (default, read-only): print the exact hole cells, the
  zero variants grouped by fragrance, and pending ingestion counts by
  reason/store, so "found but not promoted" is quantified.
- ``fill-holes``: for every hole cell, search that retailer for the
  fragrance and synchronously fetch the candidates. Report per cell:
  promoted / pending (reason) / no candidates. Cells that stay empty
  are the non-sellable-now list (no page, no price, not carried).
- ``discovery``: same, for zero variants grouped by fragrance,
  prioritising fragrances that already have a covered variant (line
  and matching proven), then fragrances with more catalog variants.

Safety: dry-run unless ``--apply``; allowlist of the three fixed
retailers only (Deloox Passo 4 JS challenge, Notino API.SH gate,
Bplatz quarantine are never touched); caps on fragrances, candidates
per query and total fetches; stop a retailer immediately on
ConnectorUnavailable (block/429) instead of hammering it; skip URLs
that already have a fresh active offer. Variant creation is never
automatic: candidates that match no catalog variant stay pending and
are reported by reason.

Run on the Fly app machine, where the catalog URL is configured::

    cd /app/backend
    /app/.venv/bin/python scripts/coverage_discovery_batch.py diagnose
    /app/.venv/bin/python scripts/coverage_discovery_batch.py fill-holes --apply
    /app/.venv/bin/python scripts/coverage_discovery_batch.py discovery --apply --max-fragrances 5
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

# Fixed retailers only (owner rule 2026-12-11). Deloox excluded until
# Passo 4 (JS challenge, never bypass); Notino gated on API.SH terms;
# Bplatz quarantined.
COVERAGE_STORE_SLUGS = ("sabina-es", "parfumzentrum-de", "easycosmetic-de")
CONNECTOR_KEYS = {
    "sabina-es": "sabina",
    "parfumzentrum-de": "parfumzentrum",
    "easycosmetic-de": "easycosmetic",
}


# ---------------------------------------------------------------- pure logic
def hole_cells(rows):
    """rows: variant dicts with publishable_by_store. Return hole cells.

    A hole is a variant with at least one publishable offer among the
    fixed retailers and a zero cell at another fixed retailer. It does
    not prove the retailer sells that format; filling it is attempted
    and the outcome (promoted/pending/no candidates) decides.
    """
    cells = []
    for row in rows:
        counts = row["publishable_by_store"]
        if sum(counts.values()) == 0:
            continue
        for slug in COVERAGE_STORE_SLUGS:
            if counts.get(slug, 0) == 0:
                cells.append({**row, "store_slug": slug})
    return cells


def zero_fragrance_targets(rows, max_fragrances):
    """Group zero variants by fragrance, prioritised for discovery.

    Priority: (a) fragrances with at least one covered variant first
    (the line exists at a fixed retailer and matching is proven),
    (b) then more zero variants in the catalog. Deterministic order.
    """
    covered_fragrances = {
        (row["brand"], row["fragrance"])
        for row in rows
        if sum(row["publishable_by_store"].values()) > 0
    }
    grouped = defaultdict(list)
    for row in rows:
        if sum(row["publishable_by_store"].values()) == 0:
            grouped[(row["brand"], row["fragrance"])].append(row)
    targets = [
        {
            "brand": brand,
            "fragrance": fragrance,
            "query": f"{brand} {fragrance}".strip(),
            "zero_variants": variants,
            "has_covered_variant": (brand, fragrance) in covered_fragrances,
        }
        for (brand, fragrance), variants in grouped.items()
    ]
    targets.sort(
        key=lambda t: (
            not t["has_covered_variant"],
            -len(t["zero_variants"]),
            t["brand"].lower(),
            t["fragrance"].lower(),
        )
    )
    return targets[:max_fragrances]


def rotate(targets, offset):
    """Rotate target list so repeated runs advance past stuck targets.

    Observed 11 Dec 2026: fill-holes runs #11/#12 produced identical
    OUTCOMES because targets are sorted and every run took the same
    first --max-cells; targets that stay pending blocked all later
    hole cells forever.
    """
    if not targets:
        return targets
    offset %= len(targets)
    return targets[offset:] + targets[:offset]


def hole_fragrance_targets(rows):
    """Unique (store, fragrance) searches needed to attempt hole cells."""
    seen = {}
    for cell in hole_cells(rows):
        key = (cell["store_slug"], cell["brand"], cell["fragrance"])
        seen.setdefault(
            key,
            {
                "store_slug": cell["store_slug"],
                "brand": cell["brand"],
                "fragrance": cell["fragrance"],
                "query": f"{cell['brand']} {cell['fragrance']}".strip(),
                "cells": [],
            },
        )["cells"].append(cell)
    return [seen[key] for key in sorted(seen)]


# ---------------------------------------------------------------- DB reads
def _variant_rows(session, now):
    from sqlalchemy import select

    from app.models import Brand, Fragrance, ProductVariant
    from app.search.catalog import _eligible_offer_rows

    publishable_by_cell = Counter()
    for offer, store, _raw in _eligible_offer_rows(session, now):
        if store.slug in COVERAGE_STORE_SLUGS and offer.product_variant_id:
            publishable_by_cell[(offer.product_variant_id, store.slug)] += 1

    rows = []
    for variant, fragrance, brand in session.execute(
        select(ProductVariant, Fragrance, Brand)
        .join(Fragrance, ProductVariant.fragrance_id == Fragrance.id)
        .join(Brand, Fragrance.brand_id == Brand.id)
        .order_by(
            Brand.name,
            Fragrance.name,
            ProductVariant.concentration,
            ProductVariant.size_ml,
            ProductVariant.id,
        )
    ).all():
        cells = {
            slug: publishable_by_cell.get((variant.id, slug), 0)
            for slug in COVERAGE_STORE_SLUGS
        }
        rows.append(
            {
                "product_variant_id": str(variant.id),
                "brand": brand.name,
                "fragrance": fragrance.name,
                "concentration": variant.concentration,
                "size_ml": variant.size_ml,
                "publishable_by_store": cells,
            }
        )
    return rows


def _pending_counts(session):
    from sqlalchemy import func, select

    from app.models import IngestionRaw, Store

    return session.execute(
        select(Store.slug, IngestionRaw.rejection_reason, func.count())
        .join(Store, IngestionRaw.store_id == Store.id)
        .where(IngestionRaw.status == "pending")
        .group_by(Store.slug, IngestionRaw.rejection_reason)
        .order_by(func.count().desc())
    ).all()


def _fresh_offer_urls(session, now):
    from sqlalchemy import select

    from app.models import Offer, Store

    rows = session.execute(
        select(Store.slug, Offer.url)
        .join(Store, Offer.store_id == Store.id)
        .where(
            Store.slug.in_(COVERAGE_STORE_SLUGS),
            Offer.status == "active",
            Offer.captured_at >= now - timedelta(hours=24),
        )
    ).all()
    return {(slug, url) for slug, url in rows}


def _store_ids(session):
    from sqlalchemy import select

    from app.models import Store

    stores = {}
    for store in session.execute(
        select(Store).where(Store.slug.in_(COVERAGE_STORE_SLUGS))
    ).scalars():
        if store.status != "active":
            raise SystemExit(f"ERROR: store {store.slug} not active: {store.status}")
        stores[store.slug] = str(store.id)
    missing = set(COVERAGE_STORE_SLUGS) - set(stores)
    if missing:
        raise SystemExit(f"ERROR: coverage stores missing: {sorted(missing)}")
    return stores


def diagnose(session, now):
    rows = _variant_rows(session, now)
    cells = hole_cells(rows)
    zero = [r for r in rows if sum(r["publishable_by_store"].values()) == 0]
    print(
        f"SUMMARY coverage variants={len(rows)} "
        f"with_publishable={len(rows) - len(zero)} at_zero={len(zero)} "
        f"hole_cells={len(cells)}"
    )
    for cell in cells:
        print(
            "HOLE store={store} brand={brand} fragrance={fragrance} "
            "concentration={conc} size_ml={size} variant_id={vid}".format(
                store=cell["store_slug"],
                brand=cell["brand"],
                fragrance=cell["fragrance"],
                conc=cell["concentration"],
                size=cell["size_ml"],
                vid=cell["product_variant_id"],
            )
        )
    for target in zero_fragrance_targets(rows, max_fragrances=10**9):
        print(
            "ZERO_FRAGRANCE brand={brand} fragrance={fragrance} "
            "zero_variants={n} has_covered_variant={covered}".format(
                brand=target["brand"],
                fragrance=target["fragrance"],
                n=len(target["zero_variants"]),
                covered=target["has_covered_variant"],
            )
        )
    for slug, reason, count in _pending_counts(session):
        print(f"PENDING store={slug} reason={reason} count={count}")
    return rows



# ------------------------------------------------- rescue worker DB hooks
# Fase 1 (2026-12-12): app.workers.automation._run_rescue expects these
# hooks on this module. Without them the ledger honestly records
# rescue.skipped=pending_hooks_missing and coverage stays 54/548.
# Contract: _pending_rows/_catalog_variants are READ-ONLY exports of
# already-stored facts (zero retailer requests); the only write path is
# canonical_matching_gate, which re-verifies identity through the
# existing canonical matcher + persistence gates before promoting.
RESCUE_PENDING_LIMIT = 500  # bounded export; rescue dedupes + caps 50/cycle
RESCUE_EVIDENCE_MAX_AGE_HOURS = 24  # promote_offer stamps captured_at=now,
# so stale raw evidence must never be promoted as if freshly fetched.


def _first(payload, fields):
    for field in fields:
        value = payload.get(field)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return value
    return None


def _pending_row_dict(store_slug, raw_id, external_product_id, reason,
                      updated_at, payload):
    """Pure export shape consumed by fase1_next_matching/rescue_pass.

    Field aliases mirror app.offers.normalization so stored payloads
    from any connector export identically. Nothing is inferred here:
    missing facts stay None and the matcher keeps the row pending.
    """
    payload = payload if isinstance(payload, dict) else {}
    return {
        "ingestion_raw_id": str(raw_id),
        "store": store_slug,
        "store_slug": store_slug,
        "sku": external_product_id or _first(
            payload, ("sku", "retailer_product_id", "product_id", "id")),
        "external_product_id": external_product_id,
        "brand": _first(payload, ("brand_raw", "brand", "brand_name",
                                  "brandName", "manufacturer")),
        "name": _first(payload, ("raw_name", "name", "title",
                                 "product_name", "productName")),
        "title": _first(payload, ("title", "raw_name", "name",
                                  "product_name", "productName")),
        "concentration": _first(payload, ("concentration",
                                          "concentration_raw")),
        "size_ml": _first(payload, ("size_ml", "sizeMl", "volume_ml",
                                    "volumeMl", "format_ml", "formatMl")),
        "url": _first(payload, ("product_url", "productUrl", "url",
                                "link", "canonical_url")),
        "reason": reason,
        "updated_at": updated_at.isoformat() if updated_at else None,
        # kept for the gate only; rescue matching never reads price
        "_payload": payload,
    }


def _pending_rows(session, limit=RESCUE_PENDING_LIMIT):
    """Pending stored facts for the 3 fixed retailers, newest first."""
    from sqlalchemy import select

    from app.models import IngestionRaw, Store

    limit = max(1, min(int(limit), 1000))
    rows = session.execute(
        select(Store.slug, IngestionRaw)
        .join(Store, IngestionRaw.store_id == Store.id)
        .where(
            Store.slug.in_(COVERAGE_STORE_SLUGS),
            Store.status == "active",
            IngestionRaw.status == "pending",
        )
        .order_by(IngestionRaw.updated_at.desc(), IngestionRaw.id)
        .limit(limit)
    ).all()
    return [
        _pending_row_dict(slug, raw.id, raw.external_product_id,
                          raw.rejection_reason, raw.updated_at,
                          raw.raw_payload)
        for slug, raw in rows
    ]


def _variant_dict(variant_id, brand, fragrance, concentration, size_ml,
                  aliases=()):
    return {
        "id": str(variant_id),
        "brand": brand,
        "name": fragrance,
        "aliases": sorted({a for a in aliases if a}),
        "concentration": concentration,
        "size_ml": size_ml,
    }


def _catalog_variants(session):
    """All catalog variants in matcher shape, verified aliases only."""
    from sqlalchemy import select

    from app.models import Brand, Fragrance, FragranceAlias, ProductVariant

    aliases = {}
    for fragrance_id, alias in session.execute(
        select(FragranceAlias.fragrance_id, FragranceAlias.alias_text).where(
            FragranceAlias.verification_status.in_(("verified", "legacy"))
        )
    ).all():
        aliases.setdefault(fragrance_id, []).append(alias)
    return [
        _variant_dict(variant.id, brand.name, fragrance.name,
                      variant.concentration, variant.size_ml,
                      aliases.get(fragrance.id, ()))
        for variant, fragrance, brand in session.execute(
            select(ProductVariant, Fragrance, Brand)
            .join(Fragrance, ProductVariant.fragrance_id == Fragrance.id)
            .join(Brand, Fragrance.brand_id == Brand.id)
            .order_by(Brand.name, Fragrance.name,
                      ProductVariant.concentration,
                      ProductVariant.size_ml, ProductVariant.id)
        ).all()
    ]


def _evidence_fresh(updated_at, now=None):
    """Raw evidence must be <24h old to promote (freshness gate)."""
    if updated_at is None:
        return False
    if isinstance(updated_at, str):
        try:
            updated_at = datetime.fromisoformat(
                updated_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    now = now or datetime.now(timezone.utc)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age = now - updated_at
    return timedelta(0) <= age < timedelta(
        hours=RESCUE_EVIDENCE_MAX_AGE_HOURS)


def _gate_record(row, proposal):
    """Canonical-matcher record enriched ONLY with explicit facts.

    Concentration/size come from the proposal, which extracted them
    from explicit title/field/slug values; brand/title/url/price stay
    exactly as stored. The canonical matcher re-decides from scratch.
    """
    payload = dict(row.get("_payload") or {})
    record = {
        **payload,
        "brand": row.get("brand") or payload.get("brand"),
        "title": row.get("title") or row.get("name"),
        "concentration": proposal.get("concentration"),
        "size_ml": proposal.get("size_ml"),
        "product_url": row.get("url") or payload.get("product_url"),
        "external_product_id": row.get("external_product_id"),
    }
    return {k: v for k, v in record.items() if v is not None}


def canonical_matching_gate(session_factory, row, proposal) -> bool:
    """ONLY promotion path for rescue proposals. Fail-closed.

    Promotes iff ALL hold, in one transaction: store is a fixed active
    retailer; raw row still pending; evidence <24h; canonical matcher
    independently resolves to the SAME variant the rescue proposed;
    stored price is explicit-currency EUR >0 with explicit
    availability and absolute URL (normalize_offer + promote_offer
    gates). Any doubt returns False and the row stays pending.
    """
    from decimal import Decimal
    from uuid import UUID

    slug = row.get("store_slug") or row.get("store")
    if slug not in COVERAGE_STORE_SLUGS:
        return False
    if proposal.get("status") != "propose" or not proposal.get("variant_id"):
        return False
    if not _evidence_fresh(row.get("updated_at")):
        return False
    try:
        raw_id = UUID(str(row["ingestion_raw_id"]))
        proposed_variant_id = UUID(str(proposal["variant_id"]))
    except (KeyError, ValueError):
        return False

    from app.matching.canonical_matching import resolve_canonical_variant
    from app.models import IngestionRaw, Store
    from app.offers.normalization import normalize_offer
    from app.offers.persistence import promote_offer, record_match

    record = _gate_record(row, proposal)
    with session_factory() as session, session.begin():
        raw = session.get(IngestionRaw, raw_id)
        if raw is None or raw.status != "pending":
            return False
        store = session.get(Store, raw.store_id)
        if store is None or store.slug != slug or store.status != "active":
            return False
        canonical = resolve_canonical_variant(
            session, store_id=store.id,
            external_product_id=raw.external_product_id, record=record)
        if (canonical.match is None
                or canonical.match.product_variant_id != proposed_variant_id):
            return False
        payload = row.get("_payload") or {}
        if not payload.get("currency_explicit"):
            return False
        try:
            normalized = normalize_offer(record, retailer=slug)
        except (TypeError, ValueError):
            return False
        if (normalized.currency != "EUR"
                or not isinstance(normalized.price, Decimal)
                or not normalized.price.is_finite()
                or normalized.price <= 0
                or normalized.availability not in ("in_stock", "out_of_stock")
                or not normalized.product_url):
            return False
        record_match(
            session, ingestion_raw_id=raw_id,
            product_variant_id=proposed_variant_id,
            method="fase1_rescue_canonical_gate",
            confidence=canonical.match.confidence,
            reason=proposal.get("reason") or "unique_explicit_identity",
        )
        promote_offer(
            session, ingestion_raw_id=raw_id, price=normalized.price,
            currency=normalized.currency, url=normalized.product_url,
            availability=normalized.availability,
            source=str(record.get("source") or f"{slug}_rescue"),
            confidence=canonical.match.confidence,
        )
    return True



# ------------------------------------------------- refresh-first hooks
def _expiring_offers(session, now, limit=500):
    """Active offers of the 3 fixed retailers old enough to plan renewal.

    Read-only. Planner (app.workers.refresh_first.plan_refresh) applies
    due/urgent/expired buckets and per-retailer caps; here we only
    export explicit facts, oldest first, nothing inferred.
    """
    from sqlalchemy import select

    from app.models import Offer, Store

    rows = session.execute(
        select(Store.slug, Offer.store_id, Offer.external_product_id,
               Offer.url, Offer.captured_at, Offer.status,
               Offer.product_variant_id)
        .join(Store, Offer.store_id == Store.id)
        .where(
            Store.slug.in_(COVERAGE_STORE_SLUGS),
            Store.status == "active",
            Offer.status == "active",
            Offer.captured_at < now - timedelta(hours=12),
        )
        .order_by(Offer.captured_at.asc())
        .limit(max(1, min(int(limit), 1000)))
    ).all()
    # sole_offer: variant has exactly one active offer among the 3
    # fixed retailers in this export window's store set — losing it
    # loses the variant (Hawas Kobra, 13 Dec). Planner prioritises it.
    from sqlalchemy import func as _func
    _counts = {str(vid): n for vid, n in session.execute(
        select(Offer.product_variant_id, _func.count())
        .join(Store, Offer.store_id == Store.id)
        .where(Store.slug.in_(COVERAGE_STORE_SLUGS),
               Store.status == "active", Offer.status == "active",
               Offer.product_variant_id.is_not(None))
        .group_by(Offer.product_variant_id)).all()}
    return [
        {"store_slug": slug, "store_id": str(store_id),
         "external_product_id": external_id, "url": url,
         "captured_at": captured_at, "status": status,
         "variant_id": str(variant_id) if variant_id else None,
         "sole_offer": bool(variant_id) and _counts.get(str(variant_id), 0) == 1}
        for slug, store_id, external_id, url, captured_at, status, variant_id in rows
    ]


def _refresh_offer(session_factory, row):
    """Renew one offer via the existing legacy fetch + promotion gates.

    A single failed URL is reported and the cycle continues. A real
    retailer block is distinguished from parse/match errors so cooldown
    is applied only when the retailer actually rejected access.
    """
    from app.connectors.base import ConnectorUnavailable
    from app.workers.legacy_runtime import handle_legacy_fetch

    fetch_id = str(row.get("url") or row.get("external_product_id") or "").strip()
    if not fetch_id or not row.get("store_id"):
        return "invalid"
    try:
        result = handle_legacy_fetch(
            {"store_id": row["store_id"], "external_product_id": fetch_id})
    except ConnectorUnavailable:
        return "blocked"
    status = str(result.get("status") or "unknown")
    reason = str(result.get("reason") or "").lower()
    # Do not cool a whole store for a product-level not-found, parser,
    # identity or price problem. Only explicit transport/rate-limit
    # statuses trigger the retailer cooldown.
    if status in {"error", "failed", "unavailable"} and any(
            marker in reason for marker in
            ("429", "403", "rate_limit", "rate limit", "blocked",
             "forbidden", "captcha", "robot", "access_denied")):
        return "blocked"
    return status

# ---------------------------------------------------------------- fetching
def _discover_candidates(store_slug, query, limit):
    """Search one retailer for one query via its legacy connector."""
    from app.connectors.legacy_scrapers import build_legacy_connector

    connector_key = CONNECTOR_KEYS[store_slug]
    env_key = f"SCENTHUNTER_DISCOVERY_QUERIES_{connector_key.upper()}"
    previous = os.environ.get(env_key)
    os.environ[env_key] = query
    try:
        connector = build_legacy_connector(connector_key)
        products = asyncio.run(connector.discover_products(cursor=None, limit=limit))
    finally:
        if previous is None:
            os.environ.pop(env_key, None)
        else:
            os.environ[env_key] = previous
    urls = []
    for product in products:
        url = str(product.external_product_id or "").strip()
        if url and url not in urls:
            urls.append(url)
    return urls


def run_batch(session_factory, targets, *, apply, max_candidates, max_fetches, sleep_seconds, deadline=None):
    """targets: dicts with store_slug/query/label. Returns outcome counts."""
    if deadline is not None and time.monotonic() >= deadline:
        print("CHUNK_TIME_LIMIT reached before start; all targets deferred")
        return Counter({"deferred_time_limit": len(targets)})
    from app.connectors.base import ConnectorUnavailable
    from app.workers.legacy_runtime import handle_legacy_fetch

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        stores = _store_ids(session)
        fresh_urls = _fresh_offer_urls(session, now)

    outcomes = Counter()
    fetches = 0
    blocked_stores = set()
    for target in targets:
        if deadline is not None and time.monotonic() >= deadline:
            print("CHUNK_TIME_LIMIT reached; remaining targets deferred to next run")
            outcomes["deferred_time_limit"] += 1
            break
        slug = target["store_slug"]
        label = target["label"]
        if slug in blocked_stores:
            print(f"SKIP store={slug} label={label} reason=retailer_blocked_earlier")
            outcomes["skipped_blocked"] += 1
            continue
        if not apply:
            print(f"DRY_RUN store={slug} label={label} query={target['query']!r}")
            outcomes["dry_run"] += 1
            continue
        try:
            candidates = _discover_candidates(slug, target["query"], max_candidates)
        except ConnectorUnavailable as exc:
            print(f"BLOCKED store={slug} label={label} error={exc}", file=sys.stderr)
            blocked_stores.add(slug)
            outcomes["blocked"] += 1
            outcomes[f"blocked:{slug}"] += 1
            continue
        except Exception as exc:  # noqa: BLE001 - report per target, keep going
            print(
                f"SEARCH_ERROR store={slug} label={label} "
                f"type={type(exc).__name__} error={exc}",
                file=sys.stderr,
            )
            outcomes["search_error"] += 1
            continue
        print(f"SEARCH store={slug} label={label} candidates={len(candidates)}")
        if not candidates:
            outcomes["no_candidates"] += 1
            continue
        for url in candidates:
            if fetches >= max_fetches:
                print(f"CAP_REACHED max_fetches={max_fetches}")
                outcomes["cap_reached"] += 1
                return outcomes
            if (slug, url) in fresh_urls:
                outcomes["skipped_fresh"] += 1
                continue
            fetches += 1
            try:
                result = handle_legacy_fetch(
                    {"store_id": stores[slug], "external_product_id": url}
                )
            except Exception as exc:  # noqa: BLE001
                print(
                    f"FETCH_ERROR store={slug} label={label} url={url} "
                    f"type={type(exc).__name__} error={exc}",
                    file=sys.stderr,
                )
                outcomes["fetch_error"] += 1
                continue
            status = result.get("status")
            reason = result.get("reason")
            print(
                f"FETCH store={slug} label={label} status={status} "
                f"reason={reason} offer_id={result.get('offer_id')} url={url}"
            )
            outcomes[f"fetch_{status}"] += 1
            if status != "promoted":
                outcomes[f"fetch_{status}_reason_{reason or 'none'}"] += 1
            if sleep_seconds:
                time.sleep(sleep_seconds)
    return outcomes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=("diagnose", "fill-holes", "discovery"), default="diagnose", nargs="?"
    )
    parser.add_argument("--apply", action="store_true", help="actually fetch (default dry-run)")
    parser.add_argument("--max-fragrances", type=int, default=5)
    # Small chunks: the Fly app machine auto-stops without HTTP
    # traffic (min_machines_running=0) and kills a long background
    # batch after a few minutes (observed twice 11 Dec 2026).
    # Each run must finish well inside that window and print its
    # full log; re-running continues where the holes remain.
    parser.add_argument("--max-cells", type=int, default=5,
                        help="fill-holes: (store, fragrance) targets per run")
    parser.add_argument("--offset", type=int, default=0,
                        help="rotate targets: skip this many (store, fragrance) targets; "
                             "without it every run retries the same first targets")
    parser.add_argument("--max-minutes", type=float, default=3.0,
                        help="stop starting new targets after this many minutes")
    parser.add_argument("--max-candidates", type=int, default=40)
    parser.add_argument("--max-fetches", type=int, default=120)
    parser.add_argument("--sleep-seconds", type=float, default=1.0)
    args = parser.parse_args(argv)
    if args.max_fragrances < 1 or args.max_candidates < 1 or args.max_fetches < 1 or args.max_cells < 1 or args.offset < 0 or args.max_minutes <= 0:
        parser.error("caps must be positive")

    from app.db import make_session_factory

    session_factory = make_session_factory()
    now = datetime.now(timezone.utc)
    with session_factory() as session:
        rows = diagnose(session, now)

    if args.mode == "diagnose":
        print("DIAGNOSE_ONLY no writes performed")
        return 0

    if args.mode == "fill-holes":
        targets = [
            {
                "store_slug": t["store_slug"],
                "query": t["query"],
                "label": f"hole {t['brand']} {t['fragrance']} cells={len(t['cells'])}",
            }
            for t in rotate(hole_fragrance_targets(rows), args.offset)[: args.max_cells]
        ]
    else:
        targets = [
            {
                "store_slug": slug,
                "query": t["query"],
                "label": f"discovery {t['brand']} {t['fragrance']}",
            }
            # Rotate like fill-holes: without offset every discovery
            # run retries the same first fragrances and never advances
            # through the ~510 zero variants (run #26: 0 promotions,
            # same targets would repeat forever).
            for t in rotate(
                zero_fragrance_targets(rows, 10**9), args.offset
            )[: args.max_fragrances]
            for slug in COVERAGE_STORE_SLUGS
        ]

    print(f"BATCH mode={args.mode} apply={args.apply} targets={len(targets)}")
    outcomes = run_batch(
        session_factory,
        targets,
        apply=args.apply,
        max_candidates=args.max_candidates,
        max_fetches=args.max_fetches,
        sleep_seconds=args.sleep_seconds,
        deadline=time.monotonic() + args.max_minutes * 60,
    )
    print("OUTCOMES " + " ".join(f"{k}={v}" for k, v in sorted(outcomes.items())))

    if args.apply:
        print("AFTER coverage re-diagnosis:")
        with session_factory() as session:
            diagnose(session, datetime.now(timezone.utc))
    print("COVERAGE_DISCOVERY_BATCH=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
