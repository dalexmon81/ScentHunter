from __future__ import annotations

import unittest

from app.pricing.offer_ranking import comparison_price, offer_ranking_key, rank_offers


class OfferRankingTests(unittest.TestCase):
    def offer(self, store, price, **kwargs):
        return {
            "store": store,
            "price": str(price),
            "availability": "in_stock",
            "shipping_cost": None,
            "captured_at": "2026-11-29T10:00:00+00:00",
            "store_reliability_score": None,
            "match_confidence": None,
            **kwargs,
        }

    def test_in_stock_always_precedes_a_cheaper_sold_out_offer(self):
        sold_out = self.offer("Sold out shop", "1.00", availability="out_of_stock")
        available = self.offer("Available shop", "99.00")
        self.assertEqual(rank_offers([sold_out, available]), [available, sold_out])

    def test_declared_shipping_is_compared_as_part_of_the_price(self):
        lower_product_price = self.offer("Shop A", "40.00", shipping_cost="15.00")
        lower_comparable_cost = self.offer("Shop B", "50.00", shipping_cost="2.00")
        self.assertGreater(
            comparison_price("40.00", "15.00"),
            comparison_price("50.00", "2.00"),
        )
        self.assertEqual(
            rank_offers([lower_product_price, lower_comparable_cost]),
            [lower_comparable_cost, lower_product_price],
        )

    def test_unknown_shipping_is_not_treated_as_zero(self):
        unknown = self.offer("Unknown shipping", "20.00", shipping_cost=None)
        declared = self.offer("Declared shipping", "40.00", shipping_cost="2.00")
        self.assertEqual(rank_offers([unknown, declared]), [declared, unknown])
        self.assertIsNone(comparison_price("20.00", None))

    def test_freshness_then_reliability_then_match_confidence_break_ties(self):
        old = self.offer(
            "Old shop", "50.00", shipping_cost="5.00",
            captured_at="2026-11-28T10:00:00+00:00",
            store_reliability_score="0.99", match_confidence="1.000",
        )
        fresh = self.offer(
            "Fresh shop", "50.00", shipping_cost="5.00",
            captured_at="2026-11-29T11:00:00+00:00",
            store_reliability_score="0.50", match_confidence="0.950",
        )
        self.assertEqual(rank_offers([old, fresh]), [fresh, old])

        reliable = self.offer(
            "Reliable", "50.00", shipping_cost="5.00",
            store_reliability_score="0.99", match_confidence="0.95",
        )
        less_reliable = self.offer(
            "Less reliable", "50.00", shipping_cost="5.00",
            store_reliability_score="0.50", match_confidence="1.00",
        )
        self.assertEqual(rank_offers([less_reliable, reliable]), [reliable, less_reliable])

    def test_store_name_is_a_deterministic_final_tie_break(self):
        beta = self.offer("Beta", "50.00", shipping_cost="5.00")
        alpha = self.offer("Alpha", "50.00", shipping_cost="5.00")
        self.assertEqual(rank_offers([beta, alpha]), [alpha, beta])

    def test_invalid_shipping_is_unknown_not_a_negative_discount(self):
        self.assertIsNone(comparison_price("50.00", "-5.00"))
        self.assertIsNone(comparison_price("50.00", "NaN"))

    def test_ranking_does_not_mutate_the_input_list(self):
        rows = [self.offer("B", "20.00"), self.offer("A", "10.00")]
        original = list(rows)
        ranked = rank_offers(rows)
        self.assertEqual(rows, original)
        self.assertIsNot(ranked, rows)


if __name__ == "__main__":
    unittest.main()
