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
