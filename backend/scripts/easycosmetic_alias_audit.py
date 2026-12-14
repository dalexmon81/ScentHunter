"""Offline, non-promoting audit of reviewed Easycosmetic title aliases."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from scenthunter_next_engine.canonical_matcher import CanonicalMatcher, normalize_identity_text
from scenthunter_next_engine.catalog_repository import CatalogRepository
from scenthunter_next_engine.models import MatchStatus, RetailerOffer


@dataclass(frozen=True)
class ReviewedAlias:
    title: str
    brand: str
    fragrance: str
    concentration: str
    concentration_forms: tuple[str, ...]
    size_ml: int
    product_id: str
    variant_id: str


# Source: backend/tests/test_easycosmetic_availability.py (observed 2026-12-11);
# canonical identity and IDs: backend/product_catalog.json, SH-0030.
EASYCOSMETIC_ALIASES = (
    ReviewedAlias(
        title="French Avenue Liquid Brun Eau de Parfum Spray (100 ml)",
        brand="French Avenue", fragrance="Liquid Brun",
        concentration="Eau de Parfum", concentration_forms=("edp", "eau de parfum"),
        size_ml=100,
        product_id="SH-0030", variant_id="VAR-f87146c82d167f4c",
    ),
)
_NO_EXACT = "no_exact_canonical_name_and_brand_match"


def reviewed_alias_target(offer: RetailerOffer, catalog: CatalogRepository) -> ReviewedAlias | None:
    """Return a review candidate only for the complete, unique evidenced identity."""
    if (
        offer.retailer not in ("easycosmetic", "easycosmetic-de")
        or offer.raw_payload
        or offer.gtin_raw
        or offer.gtin_normalized
    ):
        return None
    for alias in EASYCOSMETIC_ALIASES:
        if (
            offer.raw_name.strip() != alias.title
            or normalize_identity_text(offer.brand_raw) != normalize_identity_text(alias.brand)
            or type(offer.size_ml) is not int
            or offer.size_ml != alias.size_ml
            or (offer.concentration is not None and
                normalize_identity_text(offer.concentration) not in alias.concentration_forms)
        ):
            continue
        matching = [
            (product.product_id, variant.variant_id)
            for product in catalog.all_products()
            if normalize_identity_text(product.brand) == normalize_identity_text(alias.brand)
            and normalize_identity_text(product.name) == normalize_identity_text(alias.fragrance)
            and normalize_identity_text(product.concentration) == normalize_identity_text(alias.concentration)
            for variant in product.variants
            if variant.size_ml == alias.size_ml
        ]
        if matching == [(alias.product_id, alias.variant_id)]:
            return alias
    return None


def audit(offers: list[RetailerOffer], catalog: CatalogRepository) -> dict:
    matcher = CanonicalMatcher(catalog)
    rows = []
    for offer in offers:
        baseline = matcher.match(offer)
        alias = reviewed_alias_target(offer, catalog)
        if baseline.status is MatchStatus.MATCHED:
            category = "matched_without_reviewed_alias"
            if alias:
                category = (
                    "already_exact"
                    if (baseline.canonical_product_id, baseline.canonical_variant_id)
                    == (alias.product_id, alias.variant_id)
                    else "alias_target_conflict"
                )
        elif baseline.reason == _NO_EXACT:
            category = "recoverable_by_alias_review" if alias else "leave_no_exact"
        else:
            category = "other_unresolved"
        rows.append({
            "title": offer.raw_name,
            "baseline_status": baseline.status.value,
            "baseline_reason": baseline.reason,
            "category": category,
        })
    categories = Counter(row["category"] for row in rows)
    return {
        "mode": "offline_review_only_no_promotion",
        "total": len(rows),
        "baseline_no_exact": categories["recoverable_by_alias_review"] + categories["leave_no_exact"],
        "reviewable_by_alias": categories["recoverable_by_alias_review"],
        "projected_no_exact_if_all_reviewed": categories["leave_no_exact"],
        "categories": dict(categories),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Local JSON array of retailer offers")
    parser.add_argument(
        "--catalog", type=Path,
        default=Path(__file__).resolve().parents[1] / "product_catalog.json",
    )
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        parser.error("input must be a JSON array of offer objects")
    allowed = {"retailer", "raw_name", "brand_raw", "size_ml", "concentration"}
    if any(set(row) - allowed for row in data):
        parser.error("input contains unsupported fields; review them before auditing")
    offers = [RetailerOffer(**row) for row in data]
    print(json.dumps(audit(offers, CatalogRepository.from_file(args.catalog)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
