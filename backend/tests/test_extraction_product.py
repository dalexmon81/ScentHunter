from __future__ import annotations

import unittest
from collections import UserList

from app.extraction.product import (
    extract_offer_records,
    extract_price_stock_observation,
    extract_product_record,
)


class FakeConnector:
    store_key = "fixture"

    async def fetch_product(self, external_product_id):
        if external_product_id == "missing":
            return None
        return {"title": "Sauvage", "source": "fixture"}

    async def fetch_price_and_stock(self, external_product_id):
        return {"external_product_id": external_product_id, "price": "89.90", "currency": "EUR"}


class ExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_preserves_raw_evidence_and_adds_missing_external_id(self):
        result = await extract_product_record(FakeConnector(), "SKU-1")
        self.assertEqual(result.external_product_id, "SKU-1")
        self.assertEqual(result.raw_payload["external_product_id"], "SKU-1")
        self.assertEqual(result.raw_payload["title"], "Sauvage")
        self.assertEqual(result.raw_payload["source"], "fixture")
        self.assertEqual(result.provenance.connector_key, "fixture")
        self.assertEqual(result.provenance.external_product_id, "SKU-1")
        self.assertEqual(result.provenance.source, "fixture")
        self.assertIsNotNone(result.provenance.retrieved_at)
        self.assertEqual(result.provenance.as_dict()["source_reference"], None)

    async def test_provenance_captures_source_timestamp_and_canonical_product_url(self):
        class SourcedConnector(FakeConnector):
            async def fetch_product(self, external_product_id):
                return {
                    "external_product_id": external_product_id,
                    "source_updated_at": "2026-12-04T10:00:00Z",
                    "product_url": "https://shop.example/p/sku-3",
                    "source": "retailer_jsonld",
                }
        result = await extract_product_record(SourcedConnector(), "SKU-3")
        self.assertEqual(result.provenance.source_updated_at, "2026-12-04T10:00:00Z")
        self.assertEqual(result.provenance.source_reference, "https://shop.example/p/sku-3")
        self.assertEqual(result.raw_payload["source"], "retailer_jsonld")
        self.assertNotIn("_connector_provenance", result.raw_payload)


    async def test_extracts_multiple_offers_with_distinct_retailer_identities(self):
        class MultiOfferConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return (
                    {
                        "external_product_id": "SKU-100",
                        "product_url": "https://shop.example/p/100",
                        "price": "49.90",
                    },
                    {
                        "external_product_id": "SKU-200",
                        "product_url": "https://shop.example/p/200",
                        "price": "59.90",
                    },
                )

        records = await extract_offer_records(MultiOfferConnector(), "parent-1")
        self.assertEqual(
            [record.external_product_id for record in records],
            ["SKU-100", "SKU-200"],
        )
        self.assertEqual(
            [record.provenance.external_product_id for record in records],
            ["SKU-100", "SKU-200"],
        )
        self.assertEqual(records[0].raw_payload["price"], "49.90")
        self.assertEqual(records[1].raw_payload["price"], "59.90")

    async def test_accepts_custom_sequence_implementations(self):
        class CustomSequenceConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return UserList([
                    {"external_product_id": "SKU-A", "price": "10.00"},
                    {"external_product_id": "SKU-B", "price": "12.00"},
                ])

        records = await extract_offer_records(CustomSequenceConnector(), "parent-1")
        self.assertEqual(
            [record.external_product_id for record in records],
            ["SKU-A", "SKU-B"],
        )

    async def test_rejects_string_instead_of_offer_sequence(self):
        class BrokenOffersConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return "not-an-offer-sequence"

        with self.assertRaisesRegex(TypeError, "sequence of mappings"):
            await extract_offer_records(BrokenOffersConnector(), "SKU-1")

    async def test_single_legacy_offer_inherits_requested_product_identity(self):
        records = await extract_offer_records(FakeConnector(), "SKU-1")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].external_product_id, "SKU-1")
        self.assertEqual(records[0].raw_payload["external_product_id"], "SKU-1")

    async def test_rejects_multiple_offers_without_distinct_external_ids(self):
        class AmbiguousConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return ({"price": "10.00"}, {"price": "11.00"})

        with self.assertRaisesRegex(ValueError, "distinct external_product_id"):
            await extract_offer_records(AmbiguousConnector(), "parent-1")

    async def test_rejects_duplicate_external_ids_in_multiple_offers(self):
        class DuplicateConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return (
                    {"external_product_id": "SKU-1", "price": "10.00"},
                    {"external_product_id": "SKU-1", "price": "11.00"},
                )

        with self.assertRaisesRegex(ValueError, "duplicate external_product_id"):
            await extract_offer_records(DuplicateConnector(), "parent-1")

    async def test_rejects_malformed_offer_sequence(self):
        class BrokenOffersConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return {"external_product_id": "SKU-1"}

        with self.assertRaisesRegex(TypeError, "sequence of mappings"):
            await extract_offer_records(BrokenOffersConnector(), "SKU-1")

    async def test_empty_offer_sequence_is_valid(self):
        class EmptyOffersConnector(FakeConnector):
            async def fetch_offers(self, product_key):
                return ()

        self.assertEqual(await extract_offer_records(EmptyOffersConnector(), "SKU-1"), ())

    async def test_missing_product_remains_none(self):
        result = await extract_product_record(FakeConnector(), "missing")
        self.assertIsNone(result)

    async def test_extracts_price_stock_evidence_without_rewriting_it(self):
        result = await extract_price_stock_observation(FakeConnector(), "SKU-1")
        self.assertEqual(result, {
            "external_product_id": "SKU-1", "price": "89.90", "currency": "EUR",
        })

    async def test_rejects_malformed_price_stock_observation(self):
        class BrokenConnector:
            async def fetch_price_and_stock(self, external_product_id):
                return ["not", "a", "mapping"]
        with self.assertRaisesRegex(TypeError, "must return a mapping"):
            await extract_price_stock_observation(BrokenConnector(), "SKU-1")

    async def test_rejects_empty_identifier_before_network_call(self):
        with self.assertRaisesRegex(ValueError, "external_product_id"):
            await extract_product_record(FakeConnector(), "  ")

    async def test_extracts_price_stock_observation_without_mutating_source(self):
        class PriceConnector:
            async def fetch_price_and_stock(self, external_product_id):
                return {"external_product_id": external_product_id, "price": "12.50"}
        result = await extract_price_stock_observation(PriceConnector(), "SKU-2")
        self.assertEqual(result, {"external_product_id": "SKU-2", "price": "12.50"})

    async def test_rejects_malformed_price_stock_observation(self):
        class BrokenConnector:
            async def fetch_price_and_stock(self, external_product_id):
                return None
        with self.assertRaisesRegex(TypeError, "must return a mapping"):
            await extract_price_stock_observation(BrokenConnector(), "SKU-2")

    async def test_rejects_malformed_connector_result(self):
        class BrokenConnector:
            async def fetch_product(self, external_product_id):
                return ["not", "a", "mapping"]
        with self.assertRaisesRegex(TypeError, "mapping or None"):
            await extract_product_record(BrokenConnector(), "SKU-1")


if __name__ == "__main__":
    unittest.main()
