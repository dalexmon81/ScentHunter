from __future__ import annotations

import unittest
from unittest.mock import Mock
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    Base, Brand, BrandAlias, Fragrance, FragranceAlias, Offer, PriceHistory,
    ProductVariant, ProductVariantAlias, ProductVariantGtin, Store, StoreProduct, IngestionRaw,
)
from decimal import Decimal
from app.offers.persistence import promote_offer, record_match, stage_raw_offer
from app.offers.bplatz_adapter import persist_bplatz_record
from app.matching.canonical_matching import (
    _brand_ids_for_alias, _fragrance_ids_for_alias, _gtin, resolve_canonical_variant,
)
from app.catalog.normalization import normalize_text


class CanonicalMatchingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = Store(
            id=uuid4(), name="Notino", slug="notino-fr", domain="notino.fr",
            country="FR", currency="EUR", status="active",
        )
        self.brand = Brand(
            id=uuid4(), name="Dior", slug="dior", normalized_name="dior",
        )
        self.fragrance = Fragrance(
            id=uuid4(), brand_id=self.brand.id, name="Sauvage",
            slug="sauvage",
        )
        self.variant = ProductVariant(
            id=uuid4(), fragrance_id=self.fragrance.id,
            concentration="Eau de Parfum", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False, is_mini=False,
            canonical_key="dior|sauvage|edp|100|regular",
        )
        self.session.add_all([self.store, self.brand, self.fragrance, self.variant])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_exact_gtin_has_priority_and_does_not_need_legacy_ids(self):
        self.session.add(ProductVariantGtin(
            product_variant_id=self.variant.id, gtin="3348901486392",
            normalized_gtin="3348901486392", source="manual_review",
            verification_status="verified",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-1",
            record={"gtin": "3348901486392"},
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "gtin_exact")
        self.assertEqual(str(result.match.confidence), "1.000")

    def test_deterministic_variant_match_uses_all_variant_attributes(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-2",
            record={
                "brand_raw": "Christian Dior",
                "raw_name": "Dior Sauvage Eau de Parfum 100 ml",
                "concentration": "EDP",
                "size_ml": 100,
            },
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "deterministic_variant")
        # Historical v1-shaped keys remain readable and are not rewritten.
        self.assertEqual(self.variant.canonical_key, "dior|sauvage|edp|100|regular")

    def test_size_derived_from_title_when_size_attribute_missing(self):
        # Parfumzentrum pattern: "... Eau de Parfum 100 ml (man)" with
        # no size_ml attribute stayed incomplete_variant_identity.
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-2B",
            record={
                "brand_raw": "Christian Dior",
                "raw_name": "Christian Dior Sauvage Eau de Parfum 100 ml (man)",
            },
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)

    def test_shopify_brand_attribution_title_matches_exact_variant(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SHOPIFY-1",
            record={
                "brand_raw": "Dior",
                "raw_name": "Sauvage by Dior - Men Perfume - EDP - 100 ml",
                "concentration": "EDP",
                "size_ml": 100,
            },
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "deterministic_variant")

    def test_unknown_identity_does_not_guess(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-3",
            record={"brand_raw": "Dior", "raw_name": "Dior Sauvage"},
        )
        self.assertIsNone(result.match)
        self.assertIn("incomplete", result.reason)

    def test_repeated_observation_keeps_one_offer_and_appends_price_history(self):
        first_raw_id = stage_raw_offer(
            self.session, store_id=self.store.id, raw_payload={"source_updated_at": "2026-11-24T04:00:00+00:00"},
            external_product_id="REDELIVERED-1",
        )
        record_match(self.session, ingestion_raw_id=first_raw_id,
                     product_variant_id=self.variant.id, method="gtin_exact")
        first_offer_id = promote_offer(
            self.session, ingestion_raw_id=first_raw_id, price=Decimal("89.90"),
            currency="EUR", url="https://notino.fr/p/duplicate",
            availability="in_stock", source="fixture",
        )
        second_raw_id = stage_raw_offer(
            self.session, store_id=self.store.id, raw_payload={"source_updated_at": "2026-11-24T04:00:00+00:00"},
            external_product_id="REDELIVERED-1",
        )
        record_match(self.session, ingestion_raw_id=second_raw_id,
                     product_variant_id=self.variant.id, method="gtin_exact")
        second_offer_id = promote_offer(
            self.session, ingestion_raw_id=second_raw_id, price=Decimal("89.90"),
            currency="EUR", url="https://notino.fr/p/duplicate",
            availability="in_stock", source="fixture",
        )
        self.assertEqual(first_offer_id, second_offer_id)
        self.assertEqual(
            self.session.query(PriceHistory).filter_by(offer_id=first_offer_id).count(),
            2,
        )
        offer = self.session.get(Offer, first_offer_id)
        raw = self.session.get(IngestionRaw, second_raw_id)
        self.assertIsNotNone(offer.store_product_id)
        self.assertEqual(offer.store_product_id, raw.store_product_id)
        store_product = self.session.get(StoreProduct, offer.store_product_id)
        self.assertEqual(store_product.product_variant_id, self.variant.id)
        self.assertEqual(store_product.external_product_id, "REDELIVERED-1")

    def test_valid_gtin_accepts_standard_spacing_and_hyphen_formatting(self):
        self.session.add(ProductVariantGtin(
            product_variant_id=self.variant.id, gtin="3348901486392",
            normalized_gtin="3348901486392", source="manual_review",
            verification_status="verified",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-FORMATTED-GTIN",
            record={"gtin": "334 890 148 639-2"},
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "gtin_exact")

    def test_gtin_checksum_validation_supports_all_gs1_lengths(self):
        for value in (
            "00000000",
            "000000000000",
            "0000000000000",
            "00000000000000",
        ):
            with self.subTest(value=value):
                self.assertEqual(_gtin(value), value)

    def test_conflicting_gtin_and_ean_fields_are_rejected(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="CONFLICTING-CODES",
            record={
                "gtin": "3348901368247",
                "ean": "3348901368254",
            },
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "conflicting_gtin_values")

    def test_invalid_gtin_check_digit_is_rejected(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-BAD-GTIN",
            record={"gtin": "3348901486393"},
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "invalid_gtin_or_check_digit")

    def test_valid_gtin_does_not_override_conflicting_brand_or_fragrance(self):
        self.session.add(ProductVariantGtin(
            product_variant_id=self.variant.id, gtin="3348901486392",
            normalized_gtin="3348901486392", source="manual_review",
            verification_status="verified",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-CONFLICT",
            record={
                "gtin": "3348901486392",
                "brand_raw": "Chanel",
                "raw_name": "Chanel Bleu de Chanel Eau de Parfum 100 ml",
                "concentration": "Eau de Parfum",
                "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
        self.assertIn("brand", result.reason)
        self.assertIn("fragrance", result.reason)

    def test_valid_gtin_does_not_override_concentration_or_size_conflict(self):
        self.session.add(ProductVariantGtin(
            product_variant_id=self.variant.id, gtin="3348901486392",
            normalized_gtin="3348901486392", source="manual_review",
            verification_status="verified",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-WRONG-VARIANT",
            record={
                "gtin": "3348901486392",
                "brand_raw": "Dior",
                "raw_name": "Dior Sauvage Eau de Toilette 60 ml",
                "concentration": "Eau de Toilette",
                "size_ml": 60,
            },
        )
        self.assertIsNone(result.match)
        self.assertIn("concentration", result.reason)
        self.assertIn("size_ml", result.reason)

    def test_verified_gtin_evidence_table_participates_in_canonical_matching(self):
        self.variant.gtin = None
        self.session.add(ProductVariantGtin(
            product_variant_id=self.variant.id,
            gtin="3348901486392",
            normalized_gtin="3348901486392",
            source="reviewed_test_fixture",
            verification_status="verified",
        ))
        self.session.commit()

        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="GTIN-EVIDENCE-1",
            record={"gtin": "3348901486392"},
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "gtin_exact")

    def test_store_product_identity_reuses_canonical_association_without_offer(self):
        retailer_product = StoreProduct(
            store_id=self.store.id,
            external_product_id="RETAILER-PRODUCT-1",
            product_variant_id=self.variant.id,
            status="active",
        )
        self.session.add(retailer_product)
        self.session.commit()

        result = resolve_canonical_variant(
            self.session, store_id=self.store.id,
            external_product_id="RETAILER-PRODUCT-1", record={},
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "store_external_id")

    def test_stage_match_and_promotion_link_one_stable_store_product(self):
        raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={
                "product_url": "https://notino.fr/p/stable-1",
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            },
            external_product_id="  STABLE-1  ",
        )
        raw = self.session.get(IngestionRaw, raw_id)
        self.assertEqual(raw.external_product_id, "STABLE-1")
        self.assertEqual(raw.raw_payload["title"], "Dior Sauvage Eau de Parfum 100 ml")
        self.assertIsNotNone(raw.store_product_id)
        store_product = self.session.get(StoreProduct, raw.store_product_id)
        self.assertEqual(store_product.canonical_url, "https://notino.fr/p/stable-1")
        self.assertEqual(store_product.raw_title, "Dior Sauvage Eau de Parfum 100 ml")

        record_match(
            self.session, ingestion_raw_id=raw_id,
            product_variant_id=self.variant.id, method="deterministic_variant",
        )
        offer_id = promote_offer(
            self.session, ingestion_raw_id=raw_id, price=Decimal("89.90"),
            currency="EUR", url="https://notino.fr/p/stable-1",
            availability="in_stock", source="fixture",
        )
        offer = self.session.get(Offer, offer_id)
        store_product = self.session.get(StoreProduct, raw.store_product_id)
        self.assertEqual(offer.store_product_id, store_product.id)
        self.assertEqual(store_product.product_variant_id, self.variant.id)
        self.assertEqual(store_product.status, "active")

    def test_distinct_retailer_product_ids_do_not_collapse_by_canonical_variant(self):
        offer_ids = []
        for external_id, path in (
            ("RETAILER-SKU-A", "a"),
            ("RETAILER-SKU-B", "b"),
        ):
            raw_id = stage_raw_offer(
                self.session, store_id=self.store.id,
                raw_payload={"source_updated_at": "2026-11-24T04:00:00+00:00"},
                external_product_id=external_id,
            )
            record_match(
                self.session, ingestion_raw_id=raw_id,
                product_variant_id=self.variant.id, method="deterministic_variant",
            )
            offer_ids.append(promote_offer(
                self.session, ingestion_raw_id=raw_id, price=Decimal("89.90"),
                currency="EUR", url=f"https://notino.fr/p/{path}",
                availability="in_stock", source="fixture",
            ))
        self.assertNotEqual(offer_ids[0], offer_ids[1])
        offers = self.session.query(Offer).filter(
            Offer.id.in_(offer_ids)
        ).all()
        self.assertEqual({offer.external_product_id for offer in offers}, {
            "RETAILER-SKU-A", "RETAILER-SKU-B",
        })
        self.assertEqual(len({offer.store_product_id for offer in offers}), 2)

    def test_market_country_applies_local_concentration_aliases(self):
        self.store.country = "IT"
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="ITALIAN-TITLE-1",
            record={
                "brand_raw": "Dior",
                "raw_name": "Sauvage Acqua di profumo 100 ml",
                "size_ml": 100,
            },
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)

    def test_multipack_never_matches_a_single_bottle_variant(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="MULTIPACK-1",
            record={
                "brand_raw": "Dior",
                "raw_name": "Dior Sauvage Eau de Parfum 2 x 50 ml",
                "concentration": "EDP", "size_ml": 50,
            },
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "multi_pack_requires_distinct_variant")

    def test_retailer_product_id_is_case_sensitive_and_preserves_leading_zeroes(self):
        first_id = stage_raw_offer(
            self.session, store_id=self.store.id, raw_payload={},
            external_product_id="  AbC-0007  ",
        )
        second_id = stage_raw_offer(
            self.session, store_id=self.store.id, raw_payload={},
            external_product_id="abc-0007",
        )
        first = self.session.get(IngestionRaw, first_id)
        second = self.session.get(IngestionRaw, second_id)
        self.assertEqual(first.external_product_id, "AbC-0007")
        self.assertEqual(second.external_product_id, "abc-0007")
        self.assertNotEqual(first.store_product_id, second.store_product_id)

    def test_verified_brand_and_fragrance_aliases_resolve_canonical_variant(self):
        self.session.add_all([
            BrandAlias(
                brand_id=self.brand.id, alias_text="Dior Parfums",
                normalized_alias="dior parfums", verification_status="verified",
            ),
            FragranceAlias(
                fragrance_id=self.fragrance.id, alias_text="Sauvage Intense",
                normalized_alias="sauvage intense", verification_status="verified",
            ),
        ])
        self.session.commit()

        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="ALIAS-BRAND-FRAGRANCE",
            record={
                "brand_raw": "Dior Parfums",
                "raw_name": "Sauvage Intense Eau de Parfum 100 ml",
                "concentration": "EDP", "size_ml": 100,
            },
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "deterministic_variant")

    def test_unrecognized_brand_preserves_legacy_matcher_fallback_reason(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="LEGACY-FALLBACK",
            record={
                "brand_raw": "Unseeded Retailer Brand",
                "raw_name": "Retailer Fragrance Eau de Parfum 100 ml",
                "concentration": "EDP", "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "no_canonical_variant_match")

    def test_unverified_brand_alias_is_not_used_for_matching(self):
        self.session.add(BrandAlias(
            brand_id=self.brand.id, alias_text="Dior Parfums",
            normalized_alias="dior parfums", verification_status="pending",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="PENDING-BRAND-ALIAS",
            record={
                "brand_raw": "Dior Parfums",
                "raw_name": "Sauvage Eau de Parfum 100 ml",
                "concentration": "EDP", "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "no_canonical_variant_match")

    def test_ambiguous_brand_alias_is_rejected(self):
        other_brand = Brand(
            name="Chanel", slug="chanel", normalized_name="chanel",
        )
        self.session.add(other_brand)
        self.session.flush()
        self.session.add_all([
            BrandAlias(
                brand_id=self.brand.id, alias_text="Shared Brand",
                normalized_alias="shared brand", verification_status="verified",
            ),
            BrandAlias(
                brand_id=other_brand.id, alias_text="Shared Brand",
                normalized_alias="shared brand", verification_status="verified",
            ),
        ])
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="AMBIGUOUS-BRAND",
            record={
                "brand_raw": "Shared Brand",
                "raw_name": "Sauvage Eau de Parfum 100 ml",
                "concentration": "EDP", "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "ambiguous_brand_alias")

    def test_verified_store_scoped_variant_title_alias_matches_exactly(self):
        title = "Dior Sauvage Special Retailer Title EDP 100 ml"
        self.session.add(ProductVariantAlias(
            product_variant_id=self.variant.id, store_id=self.store.id,
            alias_text=title, normalized_alias=normalize_text(title),
            verification_status="verified",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="VARIANT-ALIAS",
            record={
                "brand_raw": "Dior", "raw_name": title,
                "concentration": "EDP", "size_ml": 100,
            },
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "verified_variant_alias")

    def test_variant_alias_is_store_scoped_and_unverified_alias_is_ignored(self):
        title = "Retailer Exclusive Sauvage Title"
        other_store = Store(
            name="Other Store", slug="other-store", currency="EUR", status="active",
        )
        self.session.add(other_store)
        self.session.flush()
        self.session.add(ProductVariantAlias(
            product_variant_id=self.variant.id, store_id=self.store.id,
            alias_text=title, normalized_alias=normalize_text(title),
            verification_status="verified",
        ))
        self.session.add(ProductVariantAlias(
            product_variant_id=self.variant.id, store_id=other_store.id,
            alias_text="Pending Alias", normalized_alias="pending alias",
            verification_status="pending",
        ))
        self.session.commit()

        wrong_store = resolve_canonical_variant(
            self.session, store_id=other_store.id, external_product_id="WRONG-STORE",
            record={"raw_name": title},
        )
        pending = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="PENDING-ALIAS",
            record={"raw_name": "Pending Alias"},
        )
        self.assertIsNone(wrong_store.match)
        self.assertIsNone(pending.match)

    def test_conflicting_verified_variant_alias_targets_are_rejected(self):
        second_variant = ProductVariant(
            fragrance_id=self.fragrance.id, concentration="Eau de Parfum",
            size_ml=100, is_tester=False, is_refill=False,
            is_gift_set=False, is_mini=False,
            canonical_key="dior|sauvage|edp|100|regular|duplicate",
        )
        self.session.add(second_variant)
        self.session.flush()
        title = "Dior Sauvage Conflicting Alias EDP 100 ml"
        self.session.add_all([
            ProductVariantAlias(
                product_variant_id=self.variant.id, store_id=self.store.id,
                alias_text=title, normalized_alias=normalize_text(title),
                verification_status="verified",
            ),
            ProductVariantAlias(
                product_variant_id=second_variant.id, store_id=self.store.id,
                alias_text=title, normalized_alias=normalize_text(title),
                verification_status="verified",
            ),
        ])
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="AMBIGUOUS-VARIANT",
            record={"raw_name": title},
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "ambiguous_product_variant_alias")

    def test_known_store_external_id_reuses_existing_canonical_association(self):
        offer = Offer(
            id=uuid4(), store_id=self.store.id, product_variant_id=self.variant.id,
            external_product_id="KNOWN-1", url="https://notino.fr/p/1",
            price="89.90", currency="EUR", availability="in_stock",
            source="fixture", status="active",
        )
        self.session.add(offer)
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="KNOWN-1",
            record={},
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "store_external_id")



    def test_known_retailer_id_does_not_override_multipack_conflict(self):
        self.session.add(Offer(
            id=uuid4(), store_id=self.store.id, product_variant_id=self.variant.id,
            external_product_id="KNOWN-PACK", url="https://notino.fr/p/known-pack",
            price="89.90", currency="EUR", availability="in_stock",
            source="fixture", status="active",
        ))
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id,
            external_product_id="KNOWN-PACK",
            record={
                "brand_raw": "Dior",
                "title": "Dior Sauvage Eau de Parfum 2 x 50 ml",
                "size_ml": 50,
            },
        )
        self.assertIsNone(result.match)
        self.assertIn("multi_pack_requires_distinct_variant", result.reason)


    def test_bplatz_uses_canonical_match_before_legacy_fallback(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("legacy fallback must not run")
        result = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 100 ml",
                "brand": "Dior", "sku": "BPL-0001", "size_ml": 100,
                "price": "89.90", "currency": "EUR",
                "availability": "in_stock",
                "product_url": "https://bplatz.de/products/bpl-0001",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "promoted")
        self.assertEqual(result.product_variant_id, self.variant.id)
        self.assertIsNotNone(result.offer_id)
        matcher.match.assert_not_called()

    def test_bplatz_multipack_is_pending_and_never_uses_legacy_fallback(self):
        matcher = Mock()
        matcher.match.side_effect = AssertionError("multipack must not fall back")
        result = persist_bplatz_record(
            self.session, store_id=self.store.id,
            raw_record={
                "title": "Dior Sauvage Eau de Parfum 2 x 50 ml",
                "brand": "Dior", "sku": "BPL-PACK-2", "size_ml": 50,
                "price": "89.90", "currency": "EUR",
                "availability": "in_stock",
                "product_url": "https://shop.example/bpl-pack-2",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            },
            matcher=matcher,
        )
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.reason, "multi_pack_requires_distinct_variant")
        matcher.match.assert_not_called()


    def test_deterministic_matching_passes_retailer_market_to_brand_and_fragrance_aliases(self):
        other_brand = Brand(
            name="Chanel", slug="chanel", normalized_name="chanel",
        )
        self.session.add(other_brand)
        self.session.flush()
        other_fragrance = Fragrance(
            brand_id=other_brand.id, name="Bleu", slug="bleu",
        )
        self.session.add(other_fragrance)
        self.session.flush()
        self.session.add_all([
            BrandAlias(
                brand_id=self.brand.id, alias_text="Dior Parfums BE",
                normalized_alias="dior parfums be", locale="fr-BE",
                verification_status="verified",
            ),
            BrandAlias(
                brand_id=other_brand.id, alias_text="Dior Parfums BE",
                normalized_alias="dior parfums be", locale="fr-FR",
                verification_status="verified",
            ),
            FragranceAlias(
                fragrance_id=self.fragrance.id, alias_text="Sauvage Special BE",
                normalized_alias="sauvage special be", locale="nl-BE",
                verification_status="verified",
            ),
            FragranceAlias(
                fragrance_id=other_fragrance.id, alias_text="Sauvage Special BE",
                normalized_alias="sauvage special be", locale="nl-NL",
                verification_status="verified",
            ),
        ])
        self.session.commit()

        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="MARKET-ALIAS-BE",
            record={
                "market": "BE",
                "brand_raw": "Dior Parfums BE",
                "fragrance": "Sauvage Special BE",
                "title": "Dior Parfums BE Sauvage Special BE Eau de Parfum 100 ml",
                "concentration": "EDP",
                "size_ml": 100,
                "is_tester": False,
                "is_refill": False,
                "is_gift_set": False,
                "is_mini": False,
            },
        )
        self.assertIsNotNone(result.match)
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "deterministic_variant")

    def test_brand_and_fragrance_aliases_are_scoped_to_market_locale(self):
        from app.models import BrandAlias, FragranceAlias

        other_brand = Brand(
            name="Chanel", slug="chanel", normalized_name="chanel",
        )
        self.session.add(other_brand)
        self.session.flush()
        other_fragrance = Fragrance(
            brand_id=other_brand.id, name="Bleu", slug="bleu",
        )
        self.session.add(other_fragrance)
        self.session.flush()
        self.session.add_all([
            BrandAlias(
                brand_id=self.brand.id, alias_text="Maison Dior BE",
                normalized_alias="maison dior be", locale="fr-BE",
                verification_status="verified",
            ),
            BrandAlias(
                brand_id=other_brand.id, alias_text="Maison Dior BE",
                normalized_alias="maison dior be", locale="fr-FR",
                verification_status="verified",
            ),
            FragranceAlias(
                fragrance_id=self.fragrance.id, alias_text="Sauvage BE",
                normalized_alias="sauvage be", locale="nl-BE",
                verification_status="verified",
            ),
            FragranceAlias(
                fragrance_id=other_fragrance.id, alias_text="Sauvage BE",
                normalized_alias="sauvage be", locale="nl-NL",
                verification_status="verified",
            ),
        ])
        # One reviewed locale-tagged alias per target market. Belgium is
        # represented in Dutch here; its French locale is covered above.
        for market, locale in (
            ("LU", "lb-LU"), ("BE", "nl-BE"), ("FR", "fr-FR"),
            ("DE", "de-DE"), ("IT", "it-IT"), ("NL", "nl-NL"),
        ):
            brand_alias = f"brand alias {market.lower()}"
            fragrance_alias = f"fragrance alias {market.lower()}"
            self.session.add(BrandAlias(
                brand_id=self.brand.id, alias_text=brand_alias,
                normalized_alias=brand_alias, locale=locale,
                verification_status="verified",
            ))
            self.session.add(FragranceAlias(
                fragrance_id=self.fragrance.id, alias_text=fragrance_alias,
                normalized_alias=fragrance_alias, locale=locale,
                verification_status="verified",
            ))
        self.session.commit()

        self.assertEqual(
            _brand_ids_for_alias(self.session, "Maison Dior BE", market="BE"),
            {self.brand.id},
        )
        self.assertEqual(
            _brand_ids_for_alias(self.session, "Maison Dior BE", market="DE"),
            set(),
        )
        self.assertEqual(
            _fragrance_ids_for_alias(
                self.session, brand_ids={self.brand.id},
                fragrance_value="Sauvage BE", market="BE",
            ),
            {self.fragrance.id},
        )
        self.assertEqual(
            _fragrance_ids_for_alias(
                self.session, brand_ids={self.brand.id},
                fragrance_value="Sauvage BE", market="NL",
            ),
            set(),
        )
        for market, _locale in (
            ("LU", "lb-LU"), ("BE", "nl-BE"), ("FR", "fr-FR"),
            ("DE", "de-DE"), ("IT", "it-IT"), ("NL", "nl-NL"),
        ):
            with self.subTest(market=market):
                self.assertEqual(
                    _brand_ids_for_alias(
                        self.session, f"brand alias {market.lower()}", market=market,
                    ),
                    {self.brand.id},
                )
                self.assertEqual(
                    _fragrance_ids_for_alias(
                        self.session, brand_ids={self.brand.id},
                        fragrance_value=f"fragrance alias {market.lower()}",
                        market=market,
                    ),
                    {self.fragrance.id},
                )

    def test_known_retailer_id_refetch_ignores_trailing_gender_suffix(self):
        # Parfumzentrum titles end with "(man)": re-fetching an already
        # associated product must not conflict on the gender descriptor
        # (Liquid Brun, 2026-12-11: retailer_identity_metadata_conflict).
        offer = Offer(
            id=uuid4(), store_id=self.store.id, product_variant_id=self.variant.id,
            external_product_id="KNOWN-GENDER", url="https://example.de/p/1",
            price="89.90", currency="EUR", availability="in_stock",
            source="fixture", status="active",
        )
        self.session.add(offer)
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id,
            external_product_id="KNOWN-GENDER",
            record={
                "brand_raw": "Dior",
                "raw_name": "Dior Sauvage Eau De Parfum 100 ml (man)",
                "concentration": "Eau de Parfum",
                "size_ml": 100,
            },
        )
        self.assertEqual(result.match.product_variant_id, self.variant.id)
        self.assertEqual(result.match.method, "store_external_id")

    def test_known_retailer_id_still_conflicts_on_different_fragrance(self):
        offer = Offer(
            id=uuid4(), store_id=self.store.id, product_variant_id=self.variant.id,
            external_product_id="KNOWN-OTHER", url="https://example.de/p/2",
            price="89.90", currency="EUR", availability="in_stock",
            source="fixture", status="active",
        )
        self.session.add(offer)
        self.session.commit()
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id,
            external_product_id="KNOWN-OTHER",
            record={
                "brand_raw": "Dior",
                "raw_name": "Dior Homme Eau De Parfum 100 ml (man)",
                "concentration": "Eau de Parfum",
                "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
        self.assertIn("fragrance", result.reason)


if __name__ == "__main__":
    unittest.main()


class RetailerTitleGenderAndBrandAliasTests(unittest.TestCase):
    """fill-holes 2026-12-11: Parfumzentrum "(man)" titles and the
    "Christian Dior" brand attribution never matched deterministically."""

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.store = Store(
            id=uuid4(), name="Parfumzentrum", slug="parfumzentrum-de",
            domain="parfum-zentrum.de", country="DE", currency="EUR",
            status="active",
        )
        self.azzaro = Brand(id=uuid4(), name="Azzaro", slug="azzaro",
                            normalized_name="azzaro")
        self.dior = Brand(id=uuid4(), name="Dior", slug="dior",
                          normalized_name="dior")
        self.wanted = Fragrance(id=uuid4(), brand_id=self.azzaro.id,
                                name="Wanted Eau de Toilette",
                                slug="wanted-eau-de-toilette")
        self.sauvage = Fragrance(id=uuid4(), brand_id=self.dior.id,
                                 name="Sauvage Eau de Parfum",
                                 slug="sauvage-eau-de-parfum")
        self.wanted_variant = ProductVariant(
            id=uuid4(), fragrance_id=self.wanted.id,
            concentration="Eau de Toilette", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False,
            is_mini=False, canonical_key="azzaro|wanted|edt|100",
        )
        self.sauvage_variant = ProductVariant(
            id=uuid4(), fragrance_id=self.sauvage.id,
            concentration="Eau de Parfum", size_ml=100,
            is_tester=False, is_refill=False, is_gift_set=False,
            is_mini=False, canonical_key="dior|sauvage|edp|100",
        )
        self.session.add_all([
            self.store, self.azzaro, self.dior, self.wanted, self.sauvage,
            self.wanted_variant, self.sauvage_variant,
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_parfumzentrum_man_suffix_title_matches(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="PZ-1",
            record={
                "brand_raw": "Azzaro",
                "raw_name": "Azzaro Wanted Eau de Toilette 100 ml (man)",
                "concentration": "Eau de Toilette",
                "size_ml": 100,
            },
        )
        self.assertEqual(result.match.product_variant_id,
                         self.wanted_variant.id)
        self.assertEqual(result.match.method, "deterministic_variant")

    def test_christian_dior_title_and_man_suffix_match(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="PZ-2",
            record={
                "brand_raw": "Christian Dior",
                "raw_name": "Christian Dior Sauvage Eau de Parfum 100 ml (man)",
                "concentration": "Eau de Parfum",
                "size_ml": 100,
            },
        )
        self.assertEqual(result.match.product_variant_id,
                         self.sauvage_variant.id)

    def test_wrong_concentration_still_rejected(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="PZ-3",
            record={
                "brand_raw": "Azzaro",
                "raw_name": "Azzaro Wanted Eau de Parfum 100 ml (man)",
                "concentration": "Eau de Parfum",
                "size_ml": 100,
            },
        )
        self.assertIsNone(result.match)
