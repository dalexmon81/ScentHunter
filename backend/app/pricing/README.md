# Pricing

**Responsibility:** safe refresh of already-published offers and transparent comparison of published prices.

- `offer_refresh.py` owns refresh persistence and price-history append behavior.
- `offer_ranking.py` owns deterministic ordering of comparable published offers.
- Ranking is lexicographic, not a weighted score, until enough labelled outcome data exists to calibrate weights.

## Ranking order

1. In-stock before out-of-stock.
2. Declared shipping cost before unknown shipping cost.
3. Lowest product price plus declared shipping cost.
4. Newest observation.
5. Store reliability score, then canonical match confidence.
6. Store name as a stable final tie-break.

An unknown shipping cost is never treated as zero. When shipping is unknown for every offer, base product price is used only as a fallback ordering and the UI must label shipping as unknown. The current schema does not store comparable tax/checkout fees, so this is not advertised as a final checkout total.

**Tests:** `backend/tests/test_offer_ranking.py`.
