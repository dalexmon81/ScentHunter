"""Seed variant format flags regression tests (2026-12-11).

Azzaro The Most Wanted on Sabina: after the controlled repair detached
the two wrong associations and inserted the verified EDT bare-title
alias, both re-fetches still stopped at
``canonical_concentration_conflict``. That reason comes from the legacy
fallback matcher, which only runs when the database matcher answers
``no_canonical_variant_match``.

Root cause: seed variants carry no is_tester/is_refill/is_gift_set/
is_mini fields, and seed_catalog persisted them as NULL. The
deterministic database matcher requires the variant format to be
explicitly regular (``variant.is_tester is identity.is_tester`` with
identity flags False for a normal title), so NULL-flag variants can
never match deterministically. The seed's own canonical key already
treats an absent flag as False; the persisted row must agree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SEED = BACKEND / "scripts" / "seed_catalog.py"

FORMAT_FIELDS = ("is_tester", "is_refill", "is_gift_set", "is_mini")


class VariantFormatFlagsTests(unittest.TestCase):
    def test_absent_flags_are_regular_format(self) -> None:
        from scripts.seed_catalog import variant_format_flags

        self.assertEqual(
            variant_format_flags({"variant_id": "VAR-x", "size_ml": 50}),
            {field: False for field in FORMAT_FIELDS},
        )

    def test_explicit_flags_are_preserved(self) -> None:
        from scripts.seed_catalog import variant_format_flags

        flags = variant_format_flags(
            {"is_tester": True, "is_refill": False, "is_mini": None}
        )
        self.assertIs(flags["is_tester"], True)
        self.assertIs(flags["is_refill"], False)
        self.assertIs(flags["is_gift_set"], False)
        self.assertIs(flags["is_mini"], False)

    def test_non_boolean_flag_is_rejected(self) -> None:
        from scripts.seed_catalog import variant_format_flags

        with self.assertRaisesRegex(ValueError, "is_tester must be a boolean"):
            variant_format_flags({"is_tester": "yes"})

    def test_reconcile_fills_nulls_without_overwriting(self) -> None:
        from scripts.seed_catalog import reconcile_variant_format_flags

        row = SimpleNamespace(
            is_tester=None, is_refill=True, is_gift_set=None, is_mini=False
        )
        # Seed omits every flag: NULLs become regular, stored values stay.
        reconcile_variant_format_flags(row, {"variant_id": "VAR-x"}, "VAR-x")
        self.assertIs(row.is_tester, False)
        self.assertIs(row.is_refill, True)
        self.assertIs(row.is_gift_set, False)
        self.assertIs(row.is_mini, False)

    def test_reconcile_explicit_conflict_still_stops(self) -> None:
        from scripts.seed_catalog import reconcile_variant_format_flags

        row = SimpleNamespace(
            is_tester=True, is_refill=False, is_gift_set=False, is_mini=False
        )
        with self.assertRaisesRegex(RuntimeError, "conflicting is_tester"):
            reconcile_variant_format_flags(
                row, {"variant_id": "VAR-x", "is_tester": False}, "VAR-x"
            )


def _mini_catalog() -> dict:
    """The three Azzaro The Most Wanted products, 50 ml, no format flags.

    Names/concentrations mirror backend/product_catalog.json; ids are
    test-local so no supplemental catalog merge can interfere.
    """
    products = [
        {
            "product_id": "TEST-AZZARO-EDP",
            "brand_name": "Azzaro",
            "canonical_name": "The Most Wanted Eau de Parfum Intense",
            "concentration": "Eau de Parfum",
            "aliases": ["The Most Wanted Eau de Parfum Intense"],
        },
        {
            "product_id": "TEST-AZZARO-EDT",
            "brand_name": "Azzaro",
            "canonical_name": "The Most Wanted Eau de Toilette Intense",
            "concentration": "Eau de Toilette Intense",
            "aliases": ["The Most Wanted Intense"],
        },
        {
            "product_id": "TEST-AZZARO-PARFUM",
            "brand_name": "Azzaro",
            "canonical_name": "The Most Wanted Parfum",
            "concentration": "Parfum Intense",
            "aliases": ["The Most Wanted Parfum Intense"],
        },
    ]
    variants = [
        {
            "variant_id": f"VAR-{product['product_id']}-50",
            "product_id": product["product_id"],
            "size_ml": 50,
            "aliases": [],
            "store_mappings": [],
        }
        for product in products
    ]
    return {"products": products, "variants": variants}


class SeededMostWantedDeterministicMatchTests(unittest.TestCase):
    """End to end: seed -> deterministic match for both Sabina pages."""

    def _run_seed(self, catalog_path: Path, env: dict) -> None:
        completed = subprocess.run(
            [
                sys.executable, str(SEED), "--catalog", str(catalog_path),
                "--apply", "--seed-sabina-store",
            ],
            cwd=ROOT, env=env, text=True, capture_output=True, check=False,
        )
        self.assertEqual(
            completed.returncode, 0,
            completed.stdout + "\n" + completed.stderr,
        )
        self.assertEqual(json.loads(completed.stdout)["status"], "seeded")

    def test_sabina_edp_and_edt_pages_match_deterministically(self) -> None:
        from sqlalchemy import create_engine, select
        from sqlalchemy.orm import Session

        from app.matching.canonical_matching import resolve_canonical_variant
        from app.models import (
            Base, Fragrance, FragranceAlias, ProductVariant, Store,
        )

        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            catalog_path = temp_path / "mini_catalog.json"
            catalog_path.write_text(
                json.dumps(_mini_catalog()), encoding="utf-8"
            )
            database_url = f"sqlite:///{temp_path / 'catalog.db'}"
            engine = create_engine(database_url)
            try:
                Base.metadata.create_all(engine)
                env = os.environ.copy()
                env["SCENTHUNTER_CATALOG_DATABASE_URL"] = database_url
                self._run_seed(catalog_path, env)

                with Session(engine) as session:
                    variants = session.scalars(select(ProductVariant)).all()
                    self.assertEqual(len(variants), 3)
                    for variant in variants:
                        for field in FORMAT_FIELDS:
                            self.assertIs(getattr(variant, field), False)

                    # Simulate variants seeded before the fix (NULL flags):
                    # re-running the seed, as every deploy does, backfills.
                    for variant in variants:
                        for field in FORMAT_FIELDS:
                            setattr(variant, field, None)
                    session.commit()
                self._run_seed(catalog_path, env)

                with Session(engine) as session:
                    for variant in session.scalars(
                        select(ProductVariant)
                    ).all():
                        for field in FORMAT_FIELDS:
                            self.assertIs(getattr(variant, field), False)

                    store = session.scalar(
                        select(Store).where(Store.slug == "sabina-es")
                    )
                    self.assertIsNotNone(store)

                    # Verified bare-title alias inserted by the repair.
                    edt_fragrance = session.scalar(select(Fragrance).where(
                        Fragrance.name
                        == "The Most Wanted Eau de Toilette Intense"
                    ))
                    self.assertIsNotNone(edt_fragrance)
                    session.add(FragranceAlias(
                        fragrance_id=edt_fragrance.id,
                        alias_text="The Most Wanted",
                        normalized_alias="the most wanted",
                        locale="und",
                        alias_type="retailer_title",
                        source="manual",
                        verification_status="verified",
                    ))
                    session.flush()

                    def variant_id_for(fragrance_name: str):
                        fragrance = session.scalar(select(Fragrance).where(
                            Fragrance.name == fragrance_name
                        ))
                        variant = session.scalar(select(ProductVariant).where(
                            ProductVariant.fragrance_id == fragrance.id,
                            ProductVariant.size_ml == 50,
                        ))
                        return variant.id

                    edp = resolve_canonical_variant(
                        session,
                        store_id=store.id,
                        external_product_id="https://www.sabina.com/11526",
                        record={
                            "raw_name": "The Most Wanted Intense",
                            "brand_raw": "Azzaro",
                            "concentration": "Eau de Parfum",
                            "size_ml": 50,
                        },
                    )
                    self.assertIsNotNone(edp.match, edp.reason)
                    self.assertEqual(edp.match.method, "deterministic_variant")
                    self.assertEqual(
                        edp.match.product_variant_id,
                        variant_id_for(
                            "The Most Wanted Eau de Parfum Intense"
                        ),
                    )

                    edt = resolve_canonical_variant(
                        session,
                        store_id=store.id,
                        external_product_id="https://www.sabina.com/22609",
                        record={
                            "raw_name": "The Most Wanted",
                            "brand_raw": "Azzaro",
                            "concentration": "Eau de toilette",
                            "size_ml": 50,
                        },
                    )
                    self.assertIsNotNone(edt.match, edt.reason)
                    self.assertEqual(edt.match.method, "deterministic_variant")
                    self.assertEqual(
                        edt.match.product_variant_id,
                        variant_id_for(
                            "The Most Wanted Eau de Toilette Intense"
                        ),
                    )
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
