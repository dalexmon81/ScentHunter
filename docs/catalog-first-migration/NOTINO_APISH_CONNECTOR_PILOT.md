# Notino API.SH Catalog-First connector pilot

Status: isolated prototype only. This adapter is not exported through the package,
not registered in `notino_runtime.py`, and is not deployable as the active source.

## Source and commercial/legal gates

API.SH is a third-party public-data provider, not Notino's official API and not
CJ/VIV. API.SH Terms (updated 2026-11-12) permit storing and displaying factual
response fields such as prices, currency, availability, sizes and identifiers.
They do not grant rights to copyrighted images, descriptions or review text.
The Terms also expressly warn that systematic copying of all or a large part
of a website catalog may be restricted by database or unfair-competition laws,
including in the EU. Obtain a written API.SH response on intended catalog scale
and have the EU database-right position reviewed before any broad discovery.
An official Notino data/API agreement remains preferable if obtainable.

## Endpoint contract

- Search: `GET /notino/v1/search`, one credit/call, `q`, `country`, `sort`,
  `page`; 24 items/page; `next_page` is documented as the continuation cursor.
- Product: `GET /notino/v1/product`, one credit/call, `id`, `country`.
  Product detail includes variants, EAN, product code, price, stock, URL,
  `fetched_at`, `cached`, and `credits_used`.
- Supported countries for this adapter are restricted to FR, BE, DE, IT and NL.
  API.SH does not list LU; Luxembourg must be served only via an explicitly
  chosen supported market. Other Notino markets are rejected by configuration.
- Each endpoint supports `fresh`; repeated cached calls are still charged.
  A `fresh=1` request forces a live source fetch and should be reserved for
  deliberate price-refresh jobs, not normal catalog discovery.

## Cost controls

The public pricing page currently advertises 100 free credits/month, while
the API.SH Terms have also been observed to state 1,000. Treat the free quota
as unconfirmed and verify it in the account before budgeting. Pay-as-you-go
top-up is advertised from $15 for 7,500 credits ($2/1,000); monthly plans
from $50 for 50,000 credits ($1/1,000). API calls answered from cache are charged. Set hard daily/monthly
spend limits and per-key monthly caps in API.SH before any real request.

Illustrative initial acquisition cost: one search page plus one product-detail
call per product = 1 + N credits. A full catalog crawl is not costed until the
approved scope and page count are known.

## Implementation limits

- Query-seeded discovery only; not a claim of exhaustive catalog coverage.
- The prototype now returns a provider-aware DiscoveryPage carrying API.SH's next_page page number. The
  adapter requests that exact page on continuation; the shared dispatcher
  accepts the cursor independently of the number of variant references
  returned and queues every variant without truncating a page.
- Offline tests cover variable variant counts, provider-owned continuation,
  unsupported markets and variant-specific URL fallback. The first CI execution
  exposed and fixed a missing sanitizer helper; the corrected suite passed on
  commit a2555c2. Subsequent changes require their own CI result before acceptance.
- The existing Notino runtime still defaults discovery limit to 500, while
  this adapter accepts exactly 24 parent products per API.SH page. If this
  adapter is ever selected, runtime configuration must explicitly use 24.
  Runtime registration remains intentionally blocked pending verification.
- Only variant IDs are used as stable external IDs.
- Only explicit EUR and explicit stock states can pass publication validation.
- Provider fetch timestamp is retained as provider provenance; it is not
  represented as Notino's own source-update timestamp.
- Provider payloads are sanitized before retention: image URLs, images, descriptions and review content are removed. Only permitted factual fields and provenance are retained.
- No database writes, runtime registration, worker activation, secret creation,
  production deploy, or API call is performed by this prototype.

## Integration audit findings (2026-12-02)

The offline connector suite does not prove that the adapter can currently
publish an offer through the shared Catalog-First persistence path. A review
of `backend/app/offers/ingestion.py`, `backend/app/offers/persistence.py`,
`backend/app/models/catalog.py`, and `backend/app/workers/notino_runtime.py`
on `main` found these concrete blockers:

- The current Notino ingestion path rejects a Notino record without
  `source_updated_at` as `missing_retailer_source_updated_at`. API.SH's
  `fetched_at` is the provider's retrieval time, not a timestamp supplied by
  Notino. It must not be copied into `source_updated_at` to bypass this gate.
- The offer promotion layer independently rejects a `notino-fr` offer when
  `source_updated_at` is absent. A provider-specific freshness contract must
  be designed and reviewed before changing either gate.
- `StoreProduct` exists in the schema and migration backfill, but the current
  shared `persist_connector_record` path does not upsert a `StoreProduct`
  or set `IngestionRaw.store_product_id`. Consequently a new API.SH item
  cannot yet satisfy the intended retailer-identity linkage; promotion also
  does not currently assign `Offer.store_product_id` from that raw row.
- `notino_runtime.py` still constructs `NotinoAffiliateFeedConnector`.
  The API.SH connector remains intentionally unregistered and must not be
  selected by worker configuration until the above persistence and freshness
  contracts have dedicated tests.

These are integration blockers, not failures of the isolated adapter tests.
Do not merge or activate this connector until they are resolved and verified
with isolated persistence tests. No production database or worker was touched
during this audit.

## Required next gates

1. API.SH confirms in writing the planned commercial comparison use, catalog
   scale, storage duration and display of price/stock/identifiers.
2. Obtain an API key with strict daily/monthly and per-key spend caps.
3. Execute a bounded live FR probe (one search + one detail, maximum 2 credits),
   then validate the returned JSON shape and current source availability.
4. Execute the new offline pagination tests; then add isolated PostgreSQL
   integration tests only after gates 1-3 pass and configure any future
   API.SH runtime to request exactly 24 parent products per page.
5. Do not replace the current runtime or close PR #1052 until all acceptance
   tests pass and production change is separately authorized.

## No-CJ guarantee

This module has no import or reference to affiliate feeds, CJ, VIV, affiliate
credentials, browser automation, proxies, or Notino's blocked public storefront.


## StoreProduct follow-up audit (2026-12-02)

A subsequent review extended the retailer-identity persistence work beyond the
shared connector path:

- The shared ingestion path now creates/updates StoreProduct using only a
  retailer-scoped `external_product_id` or retailer SKU. GTIN is kept for
  canonical variant matching and is never used as a retailer listing identity.
- Bplatz's separate compatibility adapter now also upserts StoreProduct,
  links the staged IngestionRaw row, and relies on the shared promotion layer
  to attach the Offer and activate the StoreProduct only after successful
  promotion. Unmatched and normalization-failed Bplatz records retain their
  retailer identity when a retailer SKU or product URL is available.
- The Bplatz adapter no longer falls back to GTIN for retailer identity.
  Its existing persistence integration test now asserts the StoreProduct,
  IngestionRaw and Offer links and the final canonical variant association.
- Regression tests were added for the shared connector's external-ID/SKU
  precedence and for never using GTIN as StoreProduct identity.
- GitHub Actions still returned no run for the latest branch pushes at the
  time of this update. These changes are committed but their tests are not
  claimed as passing. The end-to-end Bplatz test also needs execution in CI.

This work remains isolated on the feature branch. It does not register API.SH,
change Notino runtime selection, alter freshness gates, or touch production DBs.
