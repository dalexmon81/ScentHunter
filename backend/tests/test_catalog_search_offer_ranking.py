from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Brand, Fragrance, IngestionRaw, MatchAudit, Offer, ProductVariant, Store
from app.search.catalog import search_catalog


class CatalogSearchOfferRankingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

        brand = Brand(name="Dior", slug="dior", normalized_name="dior")
        self.session.add(brand)
        self.session.flush()
        fragrance = Fragrance(brand_id=brand.id, name="Sauvage", slug="sauvage")
        self.session.add(fragrance)
        self.session.flush()
        self.variant = ProductVariant(
            fragrance_id=fragrance.id,
            concentration="Eau de Parfum",
            size_ml=100,
            is_tester=False,
            is_refill=False,
            is_gift_set=False,
            is_mini=False,
            canonical_key="dior|sauvage|edp|100|regular|standard|single|standard",
        )
        self.session.add(self.variant)
        self.session.flush()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def add_offer(
        self, *, slug, name, domain, price, shipping, availability="in_stock",
        reliability=None, confidence=None, age_hours=1,
    ):
        store = Store(
            name=name, slug=slug, domain=domain, country="BE", currency="EUR",
            status="active", reliability_score=(
                Decimal(str(reliability)) if reliability is not None else None
            ),
        )
        self.session.add(store)
        self.session.flush()
        raw = IngestionRaw(
            store_id=store.id,
            raw_payload={"currency_explicit": True},
            status="promoted",
            product_variant_id=self.variant.id,
        )
        self.session.add(raw)
        self.session.flush()
        offer = Offer(
            ingestion_raw_id=raw.id,
            store_id=store.id,
            product_variant_id=self.variant.id,
            external_product_id=f"{slug}-sku-100",
            url=f"https://{domain}/products/sauvage-100",
            price=Decimal(str(price)),
            shipping_cost=Decimal(str(shipping)) if shipping is not None else None,
            currency="EUR",
            availability=availability,
            source="ranking-fixture",
            confidence=Decimal(str(confidence)) if confidence is not None else None,
            captured_at=self.now - timedelta(hours=age_hours),
            status="active",
        )
        self.session.add(offer)
        self.session.flush()
        self.session.add(MatchAudit(
            offer_id=offer.id,
            product_variant_id=self.variant.id,
            method="test_exact",
            confidence=Decimal(str(confidence or "0.950")),
        ))
        self.session.flush()
        return offer

    def test_public_search_orders_by_stock_shipping_cost_and_quality(self):
        self.add_offer(
            slug="shop-a", name="Shop A", domain="shop-a.test",
            price="40.00", shipping="15.00", reliability="0.99",
            confidence="1.000",
        )
        self.add_offer(
            slug="shop-b", name="Shop B", domain="shop-b.test",
            price="50.00", shipping="2.00", reliability="0.50",
            confidence="0.950",
        )
        self.add_offer(
            slug="shop-c", name="Shop C", domain="shop-c.test",
            price="20.00", shipping=None, reliability="0.99",
            confidence="1.000",
        )
        self.add_offer(
            slug="shop-d", name="Shop D", domain="shop-d.test",
            price="1.00", shipping="0.00", availability="out_of_stock",
            reliability="1.00", confidence="1.000",
        )
        self.session.commit()

        result = search_catalog(
            self.session, "Dior Sauvage EDP 100 ml", now=self.now
        )
        offers = result["results"][0]["offers"]
        self.assertEqual([offer["store"] for offer in offers], [
            "Shop B", "Shop A", "Shop C", "Shop D"
        ])
        self.assertEqual(offers[0]["comparison_price"], "52.00")
        self.assertEqual(offers[1]["comparison_price"], "55.00")
        self.assertIsNone(offers[2]["comparison_price"])
        self.assertEqual(offers[0]["store_reliability_score"], "0.500")
        self.assertEqual(offers[0]["match_confidence"], "0.950")
        self.assertEqual(offers[2]["shipping_cost"], None)


if __name__ == "__main__":
    unittest.main()
