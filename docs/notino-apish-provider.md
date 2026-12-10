# Notino API.SH — single source

API.SH is the single Notino source for ScentHunter since Cleanup Block 10
(2026-12-10). The Catalog-First worker (`backend/app/workers/notino_runtime.py`)
uses `NotinoApiShConnector` as its sole provider and never falls back to
CJ/VIV; the authorized CJ/VIV feed import path
(`backend/scrapers/notino/affiliate_feed.py`,
`backend/app/connectors/notino_feed.py`, the `notino-cj-feed-import.yml`
workflow and the one-shot `bootstrap_notino_postgres.py`) was removed in
that block. The CJ feed credentials and subscription (CJ CID 8115142,
Notino.fr advertiser 4912189, subscription 324587) are recorded in the
Block 10 notes so the feed can be rebuilt if the automation is ever
redone; the code itself survives only in git history before the removal.

## Configuration

Set `APISH_API_KEY` in the application environment. Do not commit the key, add it to source control, or place it in a workflow file.

The provider is disabled when the variable is absent. ScentHunter then continues to use its bounded direct Notino.fr fallback.

## Request and cost bounds

- One Notino search request per product search.
- Up to three product-detail requests for matching perfume candidates.
- Country is fixed to `fr`, matching the existing Notino.fr connector.
- API.SH documents one credit per endpoint call.
- Product-detail variant prices must be EUR, have a valid Notino.fr product URL, and match the product identity.
- A requested size must match a returned variant size. Ambiguous sizes are not silently substituted.
- API errors do not make a product unavailable; the existing direct fallback remains available.

## Data and attribution

API.SH is an independent third-party provider, not an official Notino API. Returned prices and stock are public storefront data and may change. Affiliate attribution is not supplied by this provider; do not label these URLs as CJ affiliate links.

Documentation: https://api.sh/docs/notino-search and https://api.sh/docs/notino-product.

## Catalog-First runtime status (Block 10, 2026-12-10)

The Catalog-First worker selects `NotinoApiShConnector`
(`backend/app/workers/notino_runtime.py`, country `fr`). The 2026-12-04
gates for adopting API.SH are resolved as follows:

1. `source_updated_at` is never faked from API.SH `fetched_at`: the
   ingestion gate (`backend/app/offers/ingestion.py`) accepts API.SH
   records only with a fresh uncached provider observation
   (`backend/app/connectors/notino_provider_freshness.py`,
   at most 15 minutes old), and public search still requires a
   retailer `source_updated_at` no older than 12 hours for `notino-fr`
   (`backend/app/search/catalog.py`).
2. The provider freshness policy above is the policy: `fresh=1`, uncached
   observations only, 15-minute maximum age.
3. API.SH discovery is paginated at 24 parent products per page with
   provider-owned page cursors (`NotinoApiShConnector.page_size`).
4. Only one provider writes the `notino-fr` store, so no CJ/API.SH
   identity sharing exists anymore. Offers already imported from the CJ
   feed keep displaying through the validated CJ link check
   (`backend/app/connectors/notino_links.py`, used by live search);
   no new CJ offer is imported.
5. API.SH terms and commercial-comparison use still need written
   confirmation and legal review before broad catalog acquisition —
   unchanged, still open.

## Bounded live probe harness

The isolated live smoke script now performs exactly one search request and at
most one product-detail request (maximum two endpoint calls/credits under the
documented one-credit-per-call model). It is read-only and does not connect to
PostgreSQL, start workers, or invoke CJ/VIV. No workflow runs it: invoke
`backend/scripts/smoke_apish_notino.py` manually only after confirming that
an `APISH_API_KEY` repository secret exists and approving the maximum two
API.SH credits for this live probe.
