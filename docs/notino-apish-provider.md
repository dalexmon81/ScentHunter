# Notino API.SH fallback

ScentHunter can optionally use API.SH as a Notino public-data provider when the authorized CJ feed has no matching offer.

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

## Bounded live probe harness

The isolated live smoke script now performs exactly one search request and at
most one product-detail request (maximum two endpoint calls/credits under the
documented one-credit-per-call model). It is read-only and does not connect to
PostgreSQL, start workers, or invoke CJ/VIV. A manual-only GitHub Actions
workflow can run it using the repository secret `APISH_API_KEY`; no live call
is made by normal pushes or pull requests.

## Catalog-First runtime status (2026-12-04)

The API.SH helper in `backend/scrapers/notino/scraper.py` is currently a
legacy scraper-search fallback. It is not the Catalog-First background
connector and does not make the PostgreSQL Notino worker use API.SH.

The Catalog-First worker still selects `NotinoAffiliateFeedConnector`
(`backend/app/workers/notino_runtime.py`). The separate
`NotinoApiShConnector` prototype remains on its isolated feature branch and
must not be copied into the active runtime without resolving these gates:

1. The shared Notino ingestion and offer-promotion paths require a
   retailer-supplied `source_updated_at`. API.SH `fetched_at` is provider
   retrieval provenance, not a Notino source-update timestamp. Do not map one
   into the other or weaken the freshness checks to force publication.
2. A provider-specific freshness policy must define how cached responses are
   aged, refreshed, and rejected before API.SH offers can be promoted.
3. API.SH discovery is query-seeded and paginated at 24 parent products per
   page. The Catalog-First runtime currently uses a different default page
   size and offset pagination; provider-owned cursors must be preserved.
4. Retailer listing identity, StoreProduct linkage, and Offer uniqueness must
   be tested against existing CJ/VIV Notino identities before both providers
   share the `notino-fr` store.
5. The API.SH terms and intended commercial-comparison/catalog-scale use need
   written confirmation and legal review before broad catalog acquisition.

The new manual smoke workflow is deliberately limited to one search and at
most one product-detail request. It performs no database writes and is not
run by push or pull-request events. Do not dispatch it until the operator has
confirmed that an `APISH_API_KEY` repository secret exists and approves the
maximum two API.SH credits for this live probe.

No API.SH live request, PostgreSQL write, worker activation, migration or
production deployment has been performed as part of this change.
