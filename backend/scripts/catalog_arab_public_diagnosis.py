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
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.catalog.catalog_arab import (  # noqa: E402
    MAX_BATCH,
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


def summarize_expansion(
    proposals: list[dict], catalog_index=None, *, max_batch=200,
) -> dict:
    """Render one expansion with reasons and concrete source-title examples."""
    result = expand_catalog(
        proposals, catalog_index=catalog_index, max_batch=max_batch,
    )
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
        "truncated_over_cap": result["counts"]["truncated_over_cap"],
        "attributed_by_retailer": _summarize_attribution(
            proposals, result["identity_outcomes"], proposal_identity,
        ),
        "examples_by_reason": {
            reason: group["examples"] for reason, group in sorted(review.items())
        },
    }


def _summarize_attribution(proposals, identity_outcomes, identity_parser):
    """Attribute combined expansion outcomes to each source retailer."""
    outcomes = {
        tuple(item["identity_key"]): item
        for item in identity_outcomes if item.get("identity_key") is not None
    }
    valid_groups: dict[tuple, dict[str, list[dict]]] = defaultdict(
        lambda: defaultdict(list)
    )
    invalid = []
    proposal_totals = Counter()
    for proposal in proposals:
        key, record = identity_parser(proposal)
        if key is None:
            retailer = str(
                (record.get("retailer") if isinstance(record, dict) else None)
                or proposal.get("retailer") or "?"
            ).strip().lower()
            proposal_totals[retailer] += 1
            invalid.append({
                "retailer": retailer,
                "reason": record if isinstance(record, str) else "unknown",
                "title": proposal.get("title"),
                "url": proposal.get("url"),
            })
            continue
        retailer = str(record.get("retailer") or "?").strip().lower()
        proposal_totals[retailer] += 1
        valid_groups[key][retailer].append(record)

    attributed = {}

    def store_for(retailer):
        return attributed.setdefault(retailer, {
            "proposals": 0,
            "tier_a": {"identities": 0, "proposals": 0},
            "tier_a_truncated": {"identities": 0, "proposals": 0},
            "review_by_reason": {},
            "rejected_by_reason": {},
        })

    def add_group(retailer, category, reason, records):
        store = store_for(retailer)
        if category in {"tier_a", "tier_a_truncated"}:
            group = store[category]
        else:
            field = "review_by_reason" if category == "review" \
                else "rejected_by_reason"
            group = store[field].setdefault(reason, {
                "identities": 0, "proposals": 0, "examples": [],
            })
        group["identities"] += 1
        group["proposals"] += len(records)
        if "examples" in group:
            for record in records:
                example = {
                    "title": record.get("title"),
                    "url": record.get("url"),
                }
                if example not in group["examples"] \
                        and len(group["examples"]) < 3:
                    group["examples"].append(example)

    for item in invalid:
        add_group(
            item["retailer"], "rejected", item["reason"], [item],
        )

    for key, retailer_records in valid_groups.items():
        outcome = outcomes.get(key)
        if outcome is None:
            raise RuntimeError(
                "Expansion did not report an outcome for a parsed identity."
            )
        for retailer, records in retailer_records.items():
            state = outcome["outcome"]
            reason = outcome.get("reason")
            if state == "tier_a":
                add_group(retailer, "tier_a", None, records)
            elif state == "tier_a_truncated":
                add_group(retailer, "tier_a_truncated", None, records)
            elif state == "review":
                add_group(retailer, "review", reason, records)
            elif state == "rejected":
                add_group(retailer, "rejected", reason, records)
            elif state == "review_and_rejected":
                add_group(retailer, "review", reason, records)
                add_group(retailer, "rejected", reason, records)
            else:
                raise RuntimeError(f"Unknown expansion outcome: {state}")

    for retailer, count in proposal_totals.items():
        store_for(retailer)["proposals"] = count
    return {retailer: attributed[retailer] for retailer in sorted(attributed)}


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


def summarize_legacy_expansion(
    proposals: list[dict], existing=None, *, max_batch=200,
) -> dict:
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

    tier_a_keys = []
    identity_outcomes = []
    review_identities = review_proposals = 0
    review: dict[str, dict] = defaultdict(
        lambda: {"identities": 0, "proposals": 0, "examples": []}
    )
    for key in sorted(groups):
        records = groups[key]
        gtins = {record["gtin"] for record in records if record["gtin"]}
        retailers = {record["retailer"] for record in records
                     if record["retailer"]}
        outcome = "tier_a"
        reason = None
        if existing and key in existing:
            rejected["already_in_catalog"] += 1
            outcome, reason = "rejected", "already_in_catalog"
        elif gtins & conflicting_gtins:
            rejected["gtin_conflict"] += 1
            outcome, reason = "review_and_rejected", "gtin_conflict"
        elif len(gtins) > 1:
            rejected["identity_multiple_gtins"] += 1
            outcome, reason = (
                "review_and_rejected", "identity_multiple_gtins"
            )
        elif gtins or len(retailers) >= 2:
            tier_a_keys.append(key)
        else:
            outcome, reason = "review", "single_retailer_no_gtin"
        identity_outcomes.append({
            "identity_key": list(key),
            "outcome": outcome,
            "reason": reason,
        })
        if outcome in {"review", "review_and_rejected"}:
            group = review[reason]
            group["identities"] += 1
            group["proposals"] += len(records)
            for record in records:
                if len(group["examples"]) < 3 \
                        and record["title"] not in group["examples"]:
                    group["examples"].append(record["title"])
            review_identities += 1
            review_proposals += len(records)

    cap = max(1, min(int(max_batch or 200), MAX_BATCH))
    kept_keys = set(tier_a_keys[:cap])
    for outcome in identity_outcomes:
        key = tuple(outcome["identity_key"])
        if outcome["outcome"] == "tier_a" and key not in kept_keys:
            outcome["outcome"] = "tier_a_truncated"
            outcome["reason"] = "tier_a_batch_cap"

    seed_products = {key[:2] for key in kept_keys}
    top_review = sorted(
        review.items(),
        key=lambda item: (-item[1]["proposals"], item[0]),
    )
    return {
        "proposals": len(proposals),
        "tier_a_products": len(seed_products),
        "tier_a_variants": len(kept_keys),
        "review_identities": review_identities,
        "review_proposals": review_proposals,
        "review_by_reason": dict(sorted(review.items())),
        "top_review_blocker": (
            {"reason": top_review[0][0], **top_review[0][1]}
            if top_review else None
        ),
        "rejected_identities": sum(rejected.values()),
        "rejected_by_reason": dict(rejected),
        "truncated_over_cap": max(0, len(tier_a_keys) - len(kept_keys)),
        "attributed_by_retailer": _summarize_attribution(
            proposals, identity_outcomes, _legacy_identity,
        ),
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


def _store_product_url_key(value: str | None, allowed_host: str):
    if not value:
        return None
    parsed = urlparse(str(value).strip())
    hostname = (parsed.hostname or "").lower()
    if hostname.removeprefix("www.") != allowed_host:
        return None
    path = parsed.path.rstrip("/") or "/"
    return allowed_host, path.lower()


def correlate_pending_public_evidence(
    staged_report: dict | None,
    public_proposals: list[dict],
) -> dict:
    """Match Perfumemarket pending examples to exact public product evidence."""
    target_reason = "canonical_product_has_no_declared_variants"
    pending_rows = []
    for group in (staged_report or {}).get("staged_groups", []):
        if group.get("retailer") != "perfumemarket" \
                or group.get("reason") != target_reason:
            continue
        pending_rows.extend(
            {**example, "reason": target_reason}
            for example in group.get("examples", [])
        )

    by_url: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_title: dict[str, list[dict]] = defaultdict(list)
    for proposal in public_proposals:
        url_key = _store_product_url_key(
            proposal.get("url"), PERFUMEMARKET_HOST,
        )
        if url_key:
            by_url[url_key].append(proposal)
        title_key = normalize_text(proposal.get("title"))
        if title_key:
            by_title[title_key].append(proposal)

    evidence_rows = []
    for pending in pending_rows:
        pending_url = pending.get("url") or pending.get("external_product_id")
        url_key = _store_product_url_key(pending_url, PERFUMEMARKET_HOST)
        matches = by_url.get(url_key, []) if url_key else []
        matched_by = "product_url" if matches else None
        if not matches:
            title_key = normalize_text(pending.get("title"))
            matches = by_title.get(title_key, []) if title_key else []
            if matches:
                matched_by = "exact_title"
        evidence_rows.append({
            "pending_title": pending.get("title"),
            "pending_url": pending_url,
            "external_product_id": pending.get("external_product_id"),
            "reason": pending["reason"],
            "matched_by": matched_by,
            "public_variant_count": len(matches),
            "public_variants": [
                {
                    "vendor": item.get("vendor"),
                    "title": item.get("title"),
                    "concentration": item.get("concentration"),
                    "size_ml": item.get("size_ml"),
                    "gtin": item.get("gtin"),
                    "url": item.get("url"),
                }
                for item in matches[:10]
            ],
        })
    return {
        "reason": target_reason,
        "pending_examples_reported": len(pending_rows),
        "matched_publicly": sum(
            row["matched_by"] is not None for row in evidence_rows
        ),
        "unmatched_publicly": sum(
            row["matched_by"] is None for row in evidence_rows
        ),
        "rows": evidence_rows,
    }


def collect_public_proposals(*, now=None, sleep=time.sleep) -> tuple[dict, dict]:
    """Collect public proposals and connector collection metadata per retailer."""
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
    collection_metadata = {
        retailer: {
            "complete": collection.complete,
            "pages_fetched": collection.pages_fetched,
            "products_seen": collection.products_seen,
            "proposals": len(collection.proposals),
            "stop_reason": collection.stop_reason,
            "rejected_by_reason": dict(
                Counter(reason for _, reason in collection.rejected)
            ),
        }
        for retailer, collection in collections.items()
    }
    return proposals, collection_metadata


def run_diagnosis(
    *, now=None, sleep=time.sleep, staged_report: dict | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    proposals, collection_metadata = collect_public_proposals(now=now, sleep=sleep)
    report = {
        "generated_at": now.isoformat(),
        "read_only": True,
        "database_accessed": False,
        "collection": collection_metadata,
    }
    report["pending_product_evidence"] = correlate_pending_public_evidence(
        staged_report, proposals["perfumemarket"],
    )
    if not all(collection["complete"] for collection in collection_metadata.values()):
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
    parser.add_argument(
        "--pending-report",
        help="Read staged pending examples from catalog_matching_diagnosis.py.",
    )
    args = parser.parse_args()
    staged_report = None
    if args.pending_report:
        staged_report = json.loads(
            Path(args.pending_report).read_text(encoding="utf-8")
        )
    report = run_diagnosis(staged_report=staged_report)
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
