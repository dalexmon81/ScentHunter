from __future__ import annotations

import unittest
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    Base, Brand, BrandAlias, Fragrance, FragranceAlias, MatchAudit, Offer, PriceHistory,
    ProductVariant, ProductVariantAlias, ProductVariantGtin, Store, StoreProduct, IngestionRaw,
)
from decimal import Decimal
from app.offers.persistence import promote_offer, record_match, stage_raw_offer
from app.offers.ingestion import persist_connector_record
from app.matching.canonical_matching import _gtin, resolve_canonical_variant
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

    def test_legacy_ingestion_import_is_same_implementation(self):
        from app.services.connector_ingestion import persist_connector_record as legacy_ingest
        from app.offers.ingestion import persist_connector_record as canonical_ingest
        self.assertIs(legacy_ingest, canonical_ingest)

    def test_legacy_offer_persistence_import_is_same_implementation(self):
        from app.services.ingestion_persistence import promote_offer as legacy_promote
        from app.offers.persistence import promote_offer as canonical_promote
        self.assertIs(legacy_promote, canonical_promote)

    def test_legacy_service_import_is_same_implementation(self):
        from app.services.canonical_matching import resolve_canonical_variant as legacy_resolver
        from app.matching.canonical_matching import resolve_canonical_variant as canonical_resolver
        self.assertIs(legacy_resolver, canonical_resolver)

    def test_exact_gtin_has_priority_and_does_not_need_legacy_ids(self):
        self.variant.gtin = "3348901486392"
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

    def test_persist_connector_record_marks_already_promoted_event_as_replay(self):
        class ReplayConnector:
            store_key = "notino"

        raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={"title": "Dior Sauvage 100 ml"},
            external_product_id="PERSIST-REPLAY-1", job_id="persist-replay-job",
        )
        raw = self.session.get(IngestionRaw, raw_id)
        raw.status = "promoted"
        raw.product_variant_id = self.variant.id
        offer = Offer(
            store_id=self.store.id, product_variant_id=self.variant.id,
            external_product_id="PERSIST-REPLAY-1",
            url="https://notino.fr/p/persist-replay-1",
            price=Decimal("89.90"), currency="EUR",
            availability="in_stock", source="fixture", status="active",
        )
        self.session.add(offer)
        self.session.flush()

        result = persist_connector_record(
            self.session, connector=ReplayConnector(), store_id=self.store.id,
            raw_record={"external_product_id": "PERSIST-REPLAY-1"},
            matcher=object(), event_idempotency_key="persist-replay-job",
        )
        self.assertEqual(result.status, "promoted")
        self.assertTrue(result.replayed)
        self.assertEqual(result.ingestion_raw_id, raw_id)
        self.assertEqual(result.offer_id, offer.id)

    def test_same_fetch_job_replay_deduplicates_history_only_for_that_job(self):
        def promote(job_id):
            raw_id = stage_raw_offer(
                self.session, store_id=self.store.id,
                raw_payload={"source_updated_at": "2026-11-24T04:00:00+00:00"},
                external_product_id="JOB-REPLAY-1",
            )
            record_match(
                self.session, ingestion_raw_id=raw_id,
                product_variant_id=self.variant.id, method="gtin_exact",
            )
            return promote_offer(
                self.session, ingestion_raw_id=raw_id, price=Decimal("89.90"),
                currency="EUR", url="https://notino.fr/p/job-replay-1",
                availability="in_stock", source="fixture", job_id=job_id,
            )

        first_offer_id = promote("fetch-job-1")
        self.session.commit()
        replayed_offer_id = promote("fetch-job-1")
        self.session.commit()
        distinct_offer_id = promote("fetch-job-2")
        self.session.commit()

        self.assertEqual(first_offer_id, replayed_offer_id)
        self.assertEqual(first_offer_id, distinct_offer_id)
        history = self.session.query(PriceHistory).filter_by(
            offer_id=first_offer_id
        ).all()
        self.assertEqual(len(history), 2)
        self.assertEqual(
            {row.idempotency_key for row in history},
            {
                f"fetch-job-1:offer:{first_offer_id}",
                f"fetch-job-2:offer:{first_offer_id}",
            },
        )

    def test_same_raw_event_accepts_identical_match_replay_only(self):
        raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={"title": "Dior Sauvage 100 ml"},
            external_product_id="MATCH-REPLAY-1", job_id="match-job-1",
        )
        first_status = record_match(
            self.session, ingestion_raw_id=raw_id,
            product_variant_id=self.variant.id, method="gtin_exact",
        )
        replay_status = record_match(
            self.session, ingestion_raw_id=raw_id,
            product_variant_id=self.variant.id, method="gtin_exact",
        )
        self.assertEqual(first_status, "matched")
        self.assertEqual(replay_status, "matched")
        with self.assertRaisesRegex(ValueError, "conflicting match decision"):
            record_match(
                self.session, ingestion_raw_id=raw_id,
                product_variant_id=None, method="unresolved",
                reason="different decision",
            )

    def test_same_fetch_job_reuses_raw_event_and_match_audit(self):
        def stage_and_promote(job_id, payload):
            raw_id = stage_raw_offer(
                self.session, store_id=self.store.id, raw_payload=payload,
                external_product_id="RAW-EVENT-REPLAY-1", job_id=job_id,
            )
            record_match(
                self.session, ingestion_raw_id=raw_id,
                product_variant_id=self.variant.id, method="gtin_exact",
            )
            offer_id = promote_offer(
                self.session, ingestion_raw_id=raw_id,
                price=Decimal("89.90"), currency="EUR",
                url="https://notino.fr/p/raw-event-replay-1",
                availability="in_stock", source="fixture", job_id=job_id,
            )
            self.session.commit()
            return raw_id, offer_id

        first_raw_id, first_offer_id = stage_and_promote(
            "fetch-job-replay-raw-1", {
                "title": "Dior Sauvage 100 ml",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            }
        )
        replay_raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={
                "title": "Updated payload from same replay",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            },
            external_product_id="RAW-EVENT-REPLAY-1",
            job_id="fetch-job-replay-raw-1",
        )
        self.assertEqual(replay_raw_id, first_raw_id)
        replay_offer_id = promote_offer(
            self.session, ingestion_raw_id=replay_raw_id,
            price=Decimal("89.90"), currency="EUR",
            url="https://notino.fr/p/raw-event-replay-1",
            availability="in_stock", source="fixture",
            job_id="fetch-job-replay-raw-1",
        )
        self.session.commit()
        self.assertEqual(replay_offer_id, first_offer_id)

        distinct_raw_id, distinct_offer_id = stage_and_promote(
            "fetch-job-replay-raw-2", {
                "title": "Dior Sauvage 100 ml",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            }
        )
        late_replay_raw_id = stage_raw_offer(
            self.session, store_id=self.store.id,
            raw_payload={
                "title": "Dior Sauvage replay after newer observation",
                "source_updated_at": "2026-11-24T04:00:00+00:00",
            },
            external_product_id="RAW-EVENT-REPLAY-1",
            job_id="fetch-job-replay-raw-1",
        )
        late_replay_offer_id = promote_offer(
            self.session, ingestion_raw_id=late_replay_raw_id,
            price=Decimal("89.90"), currency="EUR",
            url="https://notino.fr/p/raw-event-replay-1",
            availability="in_stock", source="fixture",
            job_id="fetch-job-replay-raw-1",
        )
        self.session.commit()
        self.assertEqual(late_replay_raw_id, first_raw_id)
        self.assertEqual(late_replay_offer_id, first_offer_id)
        self.assertNotEqual(first_raw_id, distinct_raw_id)
        self.assertEqual(first_offer_id, distinct_offer_id)
        self.assertEqual(self.session.query(IngestionRaw).filter_by(
            external_product_id="RAW-EVENT-REPLAY-1"
        ).count(), 2)
        self.assertEqual(self.session.query(MatchAudit).filter_by(
            offer_id=first_offer_id
        ).count(), 2)
        self.assertEqual(self.session.query(PriceHistory).filter_by(
            offer_id=first_offer_id
        ).count(), 2)

    def test_valid_gtin_accepts_standard_spacing_and_hyphen_formatting(self):
        self.variant.gtin = "3348901486392"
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

    def test_invalid_gtin_check_digit_is_rejected(self):
        result = resolve_canonical_variant(
            self.session, store_id=self.store.id, external_product_id="SKU-BAD-GTIN",
            record={"gtin": "3348901486393"},
        )
        self.assertIsNone(result.match)
        self.assertEqual(result.reason, "invalid_gtin_or_check_digit")

    def test_valid_gtin_does_not_override_conflicting_brand_or_fragrance(self):
        self.variant.gtin = "3348901486392"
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
        self.variant.gtin = "3348901486392"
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


if __name__ == "__main__":
    unittest.main()
