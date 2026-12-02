from __future__ import annotations

import unittest

from app.offers.ingestion import _retailer_external_product_id


class RetailerExternalIdentityTests(unittest.TestCase):
    def test_prefers_retailer_external_product_id(self):
        self.assertEqual(
            _retailer_external_product_id({
                "external_product_id": "notino-123",
                "sku": "sku-123",
                "gtin": "3348901486392",
            }),
            "notino-123",
        )

    def test_uses_retailer_sku_when_external_id_is_missing(self):
        self.assertEqual(
            _retailer_external_product_id({"sku": "store-sku-123", "gtin": "3348901486392"}),
            "store-sku-123",
        )

    def test_never_uses_gtin_as_retailer_identity(self):
        self.assertIsNone(_retailer_external_product_id({"gtin": "3348901486392"}))


if __name__ == "__main__":
    unittest.main()
