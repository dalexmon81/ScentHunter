"""Controlled detach of two wrong Sabina Azzaro The Most Wanted associations.

Passo 3 (2026-12-11). Sabina page 11526 (Eau de Parfum Intense 50 ml) is
linked to the Eau de Toilette Intense variant and page 22609 (Eau de
Toilette Intense 50 ml) to the Parfum variant. Refresh renews both
without re-checking the variant, and a fetch is blocked by the known
association, so the only safe repair is: detach, then re-fetch through
the normal worker path. Page 22565 (Parfum 50 ml) is correct and is
only asserted, never modified.

Dry-run is the default and writes nothing. --apply performs, in ONE
transaction and only for the two hardcoded pages:
  * StoreProduct.product_variant_id -> NULL, status -> 'unresolved'
  * Offer.status -> 'inactive', Offer.product_variant_id -> NULL
    (inactive stops refresh; NULL removes the known-identity match and
    the offer from publication; the row, price history and audits stay)
  * one MatchAudit per offer recording the detach (audit trail)
IngestionRaw history is left untouched.

Re-promotion after detach requires promote_offer() to accept an
existing offer whose product_variant_id is NULL (model contract: NULL
means "not yet safely matched"); see the companion patch. Without it
the re-fetch is rejected and the offers simply stay inactive.

--with-edt-alias additionally inserts ONE verified FragranceAlias
"the most wanted" on the Eau de Toilette Intense fragrance, so the
bare Sabina title can match deterministically (concentration edt +
50 ml then distinguish it from the Parfum variant). This is a human
attestation (verification_status='verified'): only pass it after an
explicit data decision. It is never implied by --apply.

Every guard fails closed: unexpected page count, variant, size or
concentration aborts before any write. Idempotent: already-detached
pages are reported and skipped.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from sqlalchemy import or_, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.catalog.normalization import extract_concentration  # noqa: E402
from app.db import make_engine  # noqa: E402
from app.models import (  # noqa: E402
    Brand, Fragrance, FragranceAlias, MatchAudit, Offer, ProductVariant,
    Store, StoreProduct,
)

STORE_SLUG = "sabina-es"
# page_id -> (expected page concentration, wrong linked concentration)
TARGETS = {
    "11526": ("edp", "edt"),   # EDP Intense page, linked to EDT variant
    "22609": ("edt", "parfum"),  # EDT Intense page, linked to Parfum variant
}
GUARD_PAGE = "22565"  # Parfum page, correctly linked: assert only
EDT_ALIAS = "the most wanted"


def _find_store_product(session: Session, store: Store, page_id: str):
    needle = f"/{page_id}-"
    rows = session.scalars(
        select(StoreProduct).where(
            StoreProduct.store_id == store.id,
            or_(
                StoreProduct.external_product_id.contains(needle),
                StoreProduct.canonical_url.contains(needle),
            ),
        )
    ).all()
    if len(rows) != 1:
        raise SystemExit(
            f"ABORT page {page_id}: expected exactly 1 StoreProduct, "
            f"found {len(rows)}"
        )
    return rows[0]


def _variant_info(session: Session, variant_id):
    if variant_id is None:
        return None
    variant = session.get(ProductVariant, variant_id)
    if variant is None:
        raise SystemExit(f"ABORT: linked variant {variant_id} missing")
    fragrance = session.get(Fragrance, variant.fragrance_id)
    brand = session.get(Brand, fragrance.brand_id) if fragrance else None
    return {
        "variant_id": str(variant.id),
        "fragrance_id": str(variant.fragrance_id),
        "brand": brand.name if brand else None,
        "fragrance": fragrance.name if fragrance else None,
        "concentration_raw": variant.concentration,
        "concentration": extract_concentration(variant.concentration),
        "size_ml": variant.size_ml,
    }


def _check_most_wanted(info: dict, page_id: str) -> None:
    name = (info["fragrance"] or "").lower()
    if "most wanted" not in name or info["size_ml"] != 50:
        raise SystemExit(
            f"ABORT page {page_id}: linked variant is not a 50 ml "
            f"The Most Wanted variant: {info}"
        )


def plan(session: Session) -> dict:
    store = session.scalar(select(Store).where(Store.slug == STORE_SLUG))
    if store is None or store.status != "active":
        raise SystemExit("ABORT: sabina-es store missing or not active")

    guard = _find_store_product(session, store, GUARD_PAGE)
    guard_info = _variant_info(session, guard.product_variant_id)
    if guard_info is None:
        raise SystemExit(f"ABORT guard page {GUARD_PAGE}: not linked")
    _check_most_wanted(guard_info, GUARD_PAGE)
    if guard_info["concentration"] != "parfum":
        raise SystemExit(
            f"ABORT guard page {GUARD_PAGE}: expected Parfum variant, "
            f"found {guard_info}"
        )

    pages = {}
    for page_id, (expected, wrong) in TARGETS.items():
        sp = _find_store_product(session, store, page_id)
        offers = session.scalars(
            select(Offer).where(
                Offer.store_id == store.id,
                or_(
                    Offer.store_product_id == sp.id,
                    Offer.external_product_id == sp.external_product_id,
                ),
            )
        ).all()
        info = _variant_info(session, sp.product_variant_id)
        if info is not None:
            _check_most_wanted(info, page_id)
            if info["concentration"] not in (wrong, expected):
                raise SystemExit(
                    f"ABORT page {page_id}: linked concentration "
                    f"{info['concentration']!r} is neither the known wrong "
                    f"{wrong!r} nor the expected {expected!r}: {info}"
                )
        pages[page_id] = {
            "store_product_id": str(sp.id),
            "external_product_id": sp.external_product_id,
            "canonical_url": sp.canonical_url,
            "status": sp.status,
            "expected_concentration": expected,
            "linked_variant": info,
            "already_correct": bool(info and info["concentration"] == expected),
            "already_detached": info is None,
            "offers": [
                {
                    "offer_id": str(o.id),
                    "status": o.status,
                    "price": str(o.price),
                    "currency": o.currency,
                    "availability": o.availability,
                    "url": o.url,
                    "variant": _variant_info(session, o.product_variant_id),
                }
                for o in offers
            ],
        }
    return {
        "store": STORE_SLUG,
        "guard_page_untouched": {"page": GUARD_PAGE, "variant": guard_info},
        "pages": pages,
    }


def apply_detach(session: Session, report: dict) -> None:
    for page_id, page in report["pages"].items():
        if page["already_detached"] or page["already_correct"]:
            print(f"SKIP page {page_id}: nothing to detach")
            continue
        sp = session.get(StoreProduct, UUID(page["store_product_id"]))
        sp.product_variant_id = None
        sp.status = "unresolved"
        for offer_info in page["offers"]:
            offer = session.get(Offer, UUID(offer_info["offer_id"]))
            offer.status = "inactive"
            offer.product_variant_id = None
            session.add(MatchAudit(
                offer_id=offer.id,
                product_variant_id=None,
                method="manual_repair_detach",
                reason=(
                    f"Passo 3: Sabina page {page_id} was linked to the "
                    f"wrong The Most Wanted variant; detached for "
                    f"controlled re-fetch (expected concentration "
                    f"{page['expected_concentration']})."
                ),
                reviewed_by="passo3-sabina-repair",
            ))
        print(f"DETACHED page {page_id} "
              f"({len(page['offers'])} offer(s) inactivated)")


def apply_edt_alias(session: Session) -> None:
    """Insert the verified bare-title alias on the EDT Intense fragrance."""
    candidates = []
    for fragrance in session.scalars(select(Fragrance)).all():
        if "most wanted" not in fragrance.name.lower():
            continue
        variants = session.scalars(
            select(ProductVariant).where(
                ProductVariant.fragrance_id == fragrance.id
            )
        ).all()
        concs = {extract_concentration(v.concentration) for v in variants}
        if concs == {"edt"}:
            candidates.append(fragrance)
    if len(candidates) != 1:
        raise SystemExit(
            f"ABORT alias: expected 1 EDT-only Most Wanted fragrance, "
            f"found {len(candidates)}"
        )
    fragrance = candidates[0]
    existing = session.scalar(
        select(FragranceAlias).where(
            FragranceAlias.fragrance_id == fragrance.id,
            FragranceAlias.normalized_alias == EDT_ALIAS,
            FragranceAlias.locale == "und",
        )
    )
    if existing is not None:
        print(f"ALIAS already present ({existing.verification_status})")
        if existing.verification_status not in ("verified", "legacy"):
            raise SystemExit("ABORT alias: present but not trusted; review")
        return
    session.add(FragranceAlias(
        fragrance_id=fragrance.id,
        alias_text="The Most Wanted",
        normalized_alias=EDT_ALIAS,
        locale="und",
        alias_type="retailer_title",
        source="manual",
        verification_status="verified",
    ))
    print(f"ALIAS inserted on fragrance {fragrance.name!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="detach the two associations (default dry-run)")
    parser.add_argument("--with-edt-alias", action="store_true",
                        help="also insert the verified EDT bare-title alias; "
                             "requires --apply and an explicit data decision")
    args = parser.parse_args()
    if args.with_edt_alias and not args.apply:
        parser.error("--with-edt-alias requires --apply")

    engine = make_engine()
    try:
        with Session(engine) as session:
            # One transaction for plan + optional writes: guards are
            # checked against the exact state being modified, and a
            # dry-run rolls back (it writes nothing anyway).
            transaction = session.begin()
            report = plan(session)
            print(json.dumps(report, indent=2, default=str))
            if not args.apply:
                transaction.rollback()
                print("DRY_RUN: no writes. Re-run with --apply to detach.")
                return 0
            apply_detach(session, report)
            if args.with_edt_alias:
                apply_edt_alias(session)
            transaction.commit()
            print("APPLIED. Next: re-fetch pages 11526 and 22609 through "
                  "handle_legacy_fetch, then verify live search.")
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
