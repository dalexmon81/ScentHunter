"""Read-only public Shopify dry-run for Orioudh and Perfumemarket identities.

Per retailer, performs sequential GETs to the public products.json endpoint
(minimum two-second spacing, maximum twenty pages), parses proposals through
the production connectors, and compares the current expansion with the
previous retailer-local identity grouping. It never writes to the database.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.catalog.catalog_arab import (  # noqa: E402
    expand_catalog,
    extract_fragrance_name,
    gs1_valid,
    normalize_concentration,
    normalize_text,
    proposal_identity,
)
from app.connectors.perfumemarket_shopify import (  # noqa: E402
    HOST as PERFUMEMARKET_HOST,
    StoreEvidence,
    collect_catalog as collect_perfumemarket,
    dated_check_valid as perfumemarket_check_valid,
)
from app.connectors.shopify_orioudh_live import (  # noqa: E402
    CurrencyEvidence,
    collect_catalog as collect_orioudh,
    dated_check_valid as orioudh_check_valid,
)
from scenthunter_next_engine.catalog_repository import (  # noqa: E402
    merge_supplemental_catalog,
)

ORI_CONFIG = json.loads(
    (ROOT / "config" / "shopify_orioudh.example.json").read_text(
        encoding="utf-8"
    )
)
PERFUMEMARKET_CONFIG = json.loads(
    (ROOT / "config" / "perfumemarket_shopify.example.json").read_text(
        encoding="utf-8"
    )
)
SHOPIFY_CHECKED_AT = datetime.fromisoformat(
    ORI_CONFIG["currency_evidence"]["checked_at"]
).replace(tzinfo=timezone.utc)
ORI_ROBOTS_CHECKED_AT = datetime.fromisoformat(
    ORI_CONFIG["robots_checked_at"]
).replace(tzinfo=timezone.utc)
ORI_TERMS_CHECKED_AT = datetime.fromisoformat(
    ORI_CONFIG["terms_checked_at"]
).replace(tzinfo=timezone.utc)
PERFUMEMARKET_CHECKED_AT = datetime.fromisoformat(
    PERFUMEMARKET_CONFIG["evidence"]["checked_at"]
).replace(tzinfo=timezone.utc)
PERFUMEMARKET_ROBOTS_TERMS_CHECKED_AT = datetime.fromisoformat(
    PERFUMEMARKET_CONFIG["robots_terms_checked_at"]
).replace(tzinfo=timezone.utc)
PERFUMEMARKET_EVIDENCE_URL = PERFUMEMARKET_CONFIG["evidence"][
    "currency_source_url"
]
SHOPIFY_CURRENCY_SOURCE = f"https://{ORI_CONFIG['host']}/"
MAX_PAGES = 20
PAGE_LIMIT = 250
MIN_DELAY_SECONDS = 2.0
USER_AGENT = "ScentHunter/1.0 (+https://scenthunter.fly.dev; price-comparison)"


def _fetch_page(host: str):
    def fetch(page: int):
        url = f"https://{host}/products.json?limit={PAGE_LIMIT}&page={page}"
        request = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if response.status != 200:
                    return response.status, None
                payload = json.load(response)
                return response.status, payload
        except urllib.error.HTTPError as exc:
            return exc.code, None
    return fetch


def _as_proposals(items: list, retailer: str) -> list[dict]:
    proposals = []
    for item in items:
        proposals.append({
            "retailer": retailer,
            "vendor": item.vendor,
            "title": item.title,
            "concentration": item.concentration,
            "size_ml": item.size_ml,
            "gtin": getattr(item, "gtin", None),
            "sku": getattr(item, "sku", None),
            "product_type": "Perfume" if retailer == "perfumemarket" else None,
            "url": item.url,
        })
    return proposals


def summarize_expansion(proposals: list[dict], catalog_index=None) -> dict:
    """Render one expansion with reasons and concrete source-title examples."""
    result = expand_catalog(proposals, catalog_index=catalog_index)
    review: dict[str, dict] = defaultdict(
        lambda: {"identities": 0, "proposals": 0, "examples": []}
    )
    for entry in result["review_queue"]:
        group = review[entry["reason"]]
        group["identities"] += 1
        group["proposals"] += entry["count"]
        for title in entry["examples"]:
            if len(group["examples"]) < 3 and title not in group["examples"]:
                group["examples"].append(title)

    rejected = {}
    for reason, count in sorted(result["rejected"].items()):
        rejected[reason] = {
            "count": count,
            "examples": result.get("rejected_examples", {}).get(reason, []),
        }
    top_review = sorted(
        review.items(),
        key=lambda item: (-item[1]["proposals"], item[0]),
    )
    return {
        "proposals": len(proposals),
        "tier_a_products": result["counts"]["seed_products"],
        "tier_a_variants": result["counts"]["seed_variants"],
        "review_identities": result["counts"]["review"],
        "review_proposals": sum(group["proposals"] for group in review.values()),
        "review_by_reason": dict(sorted(review.items())),
        "top_review_blocker": (
            {
                "reason": top_review[0][0],
                **top_review[0][1],
            }
            if top_review else None
        ),
        "rejected_identities": sum(result["rejected"].values()),
        "rejected_by_reason": rejected,
        "examples_by_reason": {
            reason: group["examples"] for reason, group in sorted(review.items())
        },
    }


def _legacy_identity(prop: dict):
    retailer = str(prop.get("retailer") or "").strip().lower()
    vendor = str(prop.get("vendor") or "").strip()
    title = str(prop.get("title") or "").strip()
    fragrance = prop.get("fragrance") or extract_fragrance_name(title, vendor)
    concentration = normalize_concentration(prop.get("concentration")) or \
        normalize_concentration(title)
    size = prop.get("size_ml")
    if retailer == "perfumemarket" and \
            normalize_text(prop.get("product_type")) != "perfume":
        return None, "perfumemarket_not_perfume_type"
    if not vendor or not fragrance or not concentration or not size:
        return None, "incomplete_identity"
    try:
        size = float(size)
    except (TypeError, ValueError):
        return None, "incomplete_identity"
    if size <= 0 or size > 1000:
        return None, "incomplete_identity"
    gtin = str(prop.get("gtin") or prop.get("sku") or "").strip()
    if retailer != "perfumemarket":
        gtin = str(prop.get("gtin") or "").strip()
    if gtin and not gs1_valid(gtin):
        return None, "gtin_invalid"
    return (normalize_text(vendor), normalize_text(fragrance),
            concentration, size), {
                "retailer": retailer, "gtin": gtin or None,
                "title": title, "url": prop.get("url"),
            }


def summarize_legacy_expansion(proposals: list[dict], existing=None) -> dict:
    """Reproduce the former exact-text identity and unchanged Tier A rules."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    rejected = Counter()
    for proposal in proposals:
        key, record = _legacy_identity(proposal)
        if key is None:
            rejected[record] += 1
        else:
            groups[key].append(record)

    gtin_keys: dict[str, set] = defaultdict(set)
    for key, records in groups.items():
        for record in records:
            if record["gtin"]:
                gtin_keys[record["gtin"]].add(key)
    conflicting_gtins = {
        gtin for gtin, keys in gtin_keys.items() if len(keys) > 1
    }

    seed_variants = review_identities = review_proposals = 0
    seed_products = set()
    review: dict[str, dict] = defaultdict(
        lambda: {"identities": 0, "proposals": 0, "examples": []}
    )
    for key, records in groups.items():
        gtins = {record["gtin"] for record in records if record["gtin"]}
        retailers = {record["retailer"] for record in records
                     if record["retailer"]}
        review_reason = None
        if existing and key in existing:
            rejected["already_in_catalog"] += 1
        elif gtins & conflicting_gtins:
            rejected["gtin_conflict"] += 1
            review_reason = "gtin_conflict"
        elif len(gtins) > 1:
            rejected["identity_multiple_gtins"] += 1
            review_reason = "identity_multiple_gtins"
        elif gtins or len(retailers) >= 2:
            seed_variants += 1
            seed_products.add(key[:2])
        else:
            review_reason = "single_retailer_no_gtin"
        if review_reason:
            group = review[review_reason]
            group["identities"] += 1
            group["proposals"] += len(records)
            for record in records:
                if len(group["examples"]) < 3 \
                        and record["title"] not in group["examples"]:
                    group["examples"].append(record["title"])
            review_identities += 1
            review_proposals += len(records)

    top_review = sorted(
        review.items(),
        key=lambda item: (-item[1]["proposals"], item[0]),
    )
    return {
        "proposals": len(proposals),
        "tier_a_products": len(seed_products),
        "tier_a_variants": seed_variants,
        "review_identities": review_identities,
        "review_proposals": review_proposals,
        "review_by_reason": dict(sorted(review.items())),
        "top_review_blocker": (
            {"reason": top_review[0][0], **top_review[0][1]}
            if top_review else None
        ),
        "rejected_identities": sum(rejected.values()),
        "rejected_by_reason": dict(rejected),
    }


def _build_catalog_indexes(catalog_path: Path):
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    merged = merge_supplemental_catalog(raw, catalog_path)
    products = {
        product.get("product_id"): product
        for product in merged.get("products", [])
        if isinstance(product, dict) and product.get("product_id")
    }
    identity_index = {}
    product_ids_by_key: dict[tuple, set[str]] = defaultdict(set)
    legacy_index = set()

    for variant in merged.get("variants", []):
        if not isinstance(variant, dict):
            continue
        product = products.get(variant.get("product_id"))
        if not product:
            continue
        brand = product.get("brand_name")
        canonical_name = product.get("canonical_name")
        concentration = (
            variant.get("concentration") or product.get("concentration")
        )
        if not brand or not canonical_name or not concentration:
            continue
        names = [canonical_name]
        names.extend(product.get("aliases") or [])
        names.extend(variant.get("aliases") or [])
        for name in names:
            if not isinstance(name, str) or not name.strip():
                continue
            title = name.strip()
            proposal = {
                "retailer": "catalog",
                "vendor": brand,
                "title": title,
                "fragrance": extract_fragrance_name(title, brand),
                "concentration": concentration,
                "size_ml": variant.get("size_ml"),
                "is_tester": variant.get("is_tester"),
                "is_refill": variant.get("is_refill"),
                "is_gift_set": variant.get("is_gift_set"),
                "is_mini": variant.get("is_mini"),
                "is_multi_pack": variant.get("is_multi_pack"),
            }
            key, _ = proposal_identity(proposal)
            if key is None:
                continue
            identity_index[key] = product["product_id"]
            product_ids_by_key[key[:2]].add(product["product_id"])
            legacy_index.add((
                normalize_text(brand),
                normalize_text(extract_fragrance_name(title, brand)),
                normalize_concentration(concentration),
                float(variant["size_ml"]),
            ))

    for key, ids in product_ids_by_key.items():
        if len(ids) == 1:
            identity_index[key] = next(iter(ids))
    return identity_index, legacy_index


def run_diagnosis(*, now=None, sleep=time.sleep) -> dict:
    now = now or datetime.now(timezone.utc)
    if not orioudh_check_valid(
        ORI_ROBOTS_CHECKED_AT, now=now
    ) or not orioudh_check_valid(
        ORI_TERMS_CHECKED_AT, now=now
    ):
        raise RuntimeError("Orioudh robots/terms evidence is missing or expired.")
    if not perfumemarket_check_valid(
        PERFUMEMARKET_ROBOTS_TERMS_CHECKED_AT, now=now
    ):
        raise RuntimeError(
            "Perfumemarket robots/terms evidence is missing or expired."
        )
    capture = collect_orioudh(
        _fetch_page("orioudh.com"),
        "orioudh",
        captured_at=now,
        currency_evidence=CurrencyEvidence(
            retailer="orioudh", currency="EUR",
            source_url=SHOPIFY_CURRENCY_SOURCE,
            checked_at=SHOPIFY_CHECKED_AT, sample_price_match=True,
        ),
        max_pages=MAX_PAGES, delay_s=MIN_DELAY_SECONDS, sleep=sleep, now=now,
    )
    perfumemarket_capture = collect_perfumemarket(
        _fetch_page(PERFUMEMARKET_HOST),
        captured_at=now,
        evidence=StoreEvidence(
            currency="EUR",
            currency_source_url=PERFUMEMARKET_EVIDENCE_URL,
            sample_price_match=True, sku_is_gtin_sample=True,
            gtin_source_url=PERFUMEMARKET_CONFIG["evidence"][
                "gtin_source_url"
            ],
            checked_at=PERFUMEMARKET_CHECKED_AT,
        ),
        max_pages=MAX_PAGES, delay_s=MIN_DELAY_SECONDS, sleep=sleep, now=now,
    )
    collections = {
        "orioudh": capture,
        "perfumemarket": perfumemarket_capture,
    }
    proposals = {
        retailer: _as_proposals(collection.proposals, retailer)
        for retailer, collection in collections.items()
    }
    report = {
        "generated_at": now.isoformat(),
        "read_only": True,
        "database_accessed": False,
        "collection": {
            retailer: {
                "complete": collection.complete,
                "pages_fetched": collection.pages_fetched,
                "products_seen": collection.products_seen,
                "proposals": len(collection.proposals),
                "stop_reason": collection.stop_reason,
                "rejected_by_reason": collection.reason_counts(),
            }
            for retailer, collection in collections.items()
        },
    }
    if not all(collection.complete for collection in collections.values()):
        report["status"] = "incomplete_public_catalog"
        report["expansion"] = None
        return report

    catalog_path = ROOT / "backend" / "product_catalog.json"
    catalog_index, legacy_index = _build_catalog_indexes(catalog_path)
    report["status"] = "complete"
    report["expansion"] = {
        "before": {
            retailer: summarize_legacy_expansion(
                rows, existing=legacy_index,
            )
            for retailer, rows in proposals.items()
        },
        "after": {
            retailer: summarize_expansion(rows, catalog_index)
            for retailer, rows in proposals.items()
        },
        "combined_before": summarize_legacy_expansion(
            proposals["orioudh"] + proposals["perfumemarket"],
            existing=legacy_index,
        ),
        "combined_after": summarize_expansion(
            proposals["orioudh"] + proposals["perfumemarket"],
            catalog_index,
        ),
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Write the JSON report to this path.")
    args = parser.parse_args()
    report = run_diagnosis()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    if report["status"] != "complete":
        print(
            "ERROR: one or both public catalogs were incomplete; no "
            "Tier A/review conclusion was produced.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
