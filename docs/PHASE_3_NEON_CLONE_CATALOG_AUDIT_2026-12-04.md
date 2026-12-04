# Phase 3 — Neon clone catalog verification

**Date:** 2026-12-04  
**Target:** Neon branch `phase0-restore-test-2026-12-03` (`br-orange-unit-ba8jyfps`)  
**Database:** `scenthunter_offerfirst`  
**Schema revision:** `0007_catalog_identity`  
**Mode:** read-only SQL inspection; no migration, worker, seed, or write operation.

## Clone and catalog inventory

The clone was selected from the current Neon branch inventory. The older `scenthunter-release-restore-check-2026-11-24` branch is revision 0006 and was not used for the Phase 3 0007 verification.

| Entity | Rows |
|---|---:|
| Brands | 65 |
| Fragrances | 1,403 |
| Product variants | 556 |
| Stores | 13 |
| Store products | 33,250 |
| Offers | 183 |
| Price history | 15,214 |
| Raw ingestion records | 102,321 |
| Ingestion runs | 105,821 |
| Match audit records | 684 |
| Product variant GTIN records | 12 |

The 0007 clone contains 20 application tables and 27 foreign-key constraints.

## Referential-integrity results

All the following checks returned zero violations:

- StoreProduct records with a missing store.
- StoreProduct records with a broken ProductVariant reference.
- Active StoreProduct records without a canonical ProductVariant.
- IngestionRaw records with a missing store.
- IngestionRaw records with a broken StoreProduct reference or a store mismatch.
- IngestionRaw records with a broken ProductVariant reference.
- Offers with a missing store, variant, or raw-ingestion record.
- Offers whose raw record is not promoted, whose store/variant differs from the offer, or which lack a matching MatchAudit record.
- PriceHistory records pointing to a missing offer.

All 167 active StoreProduct records are linked to a canonical variant. The remaining 33,083 StoreProduct records are in `discovered` state and are not published offers.

Offer counts by retailer: Notino FR 108, Bplatz 28, Sabina ES 24, Deloox BE 7, Easycosmetic DE 7, Parfumzentrum DE 7, Orioudh 2. The two Orioudh offers belong to a quarantined store and are not eligible for public search.

## Product search and variant identity

Read-only canonical joins confirmed:

- French Avenue — Liquid Brun — Eau de Parfum — 100 ml.
- French Avenue — Liquid Brun Limited Edition — Extrait de Parfum — 150 ml.
- French Avenue — Vulcan Feu — Eau de Parfum — 100 ml.

Liquid Brun and Liquid Brun Limited Edition are separate fragrance/variant identities; concentration and size are not conflated.

At the historical snapshot time `2026-12-03T04:00:00Z`, eligible offer rows included:

| Product | Retailer | Price | Availability |
|---|---|---:|---|
| Liquid Brun 100 ml EDP | Bplatz | €31.00 | In stock |
| Liquid Brun 100 ml EDP | Sabina | €38.49 | In stock |
| Liquid Brun Limited Edition 150 ml Extrait | Bplatz | €38.89 | Out of stock |
| Liquid Brun Limited Edition 150 ml Extrait | Sabina | €46.95 | In stock |
| Vulcan Feu 100 ml EDP | Sabina | €40.37 | In stock |

The updated test derives a historical search timestamp from the clone's latest captured offer plus one hour. For this clone, that is `2026-12-03T04:33:07.251Z`. A separate read-only SQL check confirmed the Vulcan Feu/Sabina offer is still valid at that time and meets the historical freshness, currency, match-audit, store, and variant requirements.

## Freshness and public search

At the database inspection time `2026-12-04T08:40:17Z`, the newest captured offer was `2026-12-03T03:33:07Z`. There were zero offers captured in the preceding 24 hours and 167 in the preceding 48 hours.

The public catalog applies a 24-hour freshness rule. Thus, at the current inspection time, the correct public API result for this historical clone is an empty product/offer result. The test now separates two assertions:
1. historical canonical search returns a product with nested retailer offers at a timestamp when the snapshot's offers were fresh;
2. current HTTP status/search endpoints complete successfully and do not expose stale offers.

## Additional coverage limitations

- `brand_aliases`, `fragrance_aliases`, and `product_variant_aliases` are present but empty.
- All 12 `product_variant_gtins` records have `legacy` verification status; none is verified.
- Alias and verified-GTIN completeness are therefore not certified by this clone.

## Automation and validation

Updated `backend/scripts/restore_readonly_smoke.py` in PR #1069 to:
- assert 0007 StoreProduct, ingestion, offer, match-audit, and price-history relationships;
- run canonical search against the clone's historical offer time;
- exercise `GET /api/catalog/status` and `GET /api/catalog/search` at current time;
- accept an empty current search only when status confirms zero currently publishable offers;
- retain the 0006 compatibility path and retailer URL-domain validation;
- keep database identity, transaction-read-only, and least-privilege guards.

GitHub Actions syntax-validation job for commit `4d14f813227c5a1f082f7464612bcc9bb5cc2cee` completed successfully (run `47300540365`). The manual-only job `Catalog status and search against disposable Neon clone` was skipped by design on the pull request. The live HTTP smoke against the current 0007 clone is therefore **not yet certified**; it requires a manual workflow dispatch with `RESTORE_DRILL_DATABASE_URL` pointing to this exact disposable branch and a SELECT-only database role.

## Final status

- **PASS:** clone 0007 schema and catalog inventory.
- **PASS:** referential-integrity checks for StoreProduct, ingestion, Offer, MatchAudit, and PriceHistory.
- **PASS:** historical canonical product search and nested retailer-offer matching, confirmed by read-only database queries.
- **PASS:** public-search freshness expectation (zero current offers) is consistent with the 24-hour rule.
- **PASS:** smoke-harness syntax validation.
- **NOT YET CERTIFIED:** live HTTP smoke against this exact 0007 clone; the manual-only job has not been dispatched with a verified clone-specific credential.
- **NOT COVERED:** alias and verified-GTIN completeness.

No production Neon branch was modified. No database writes or migrations were performed.
