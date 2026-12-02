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
- The feature branch now updates the shared `persist_connector_record` path
  to upsert `StoreProduct` from retailer `external_product_id` or SKU, link
  `IngestionRaw.store_product_id`, and pass that identity through promotion
  to `Offer.store_product_id`. This is covered by dedicated unit tests, but
  those tests still require a confirmed CI run.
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


## Extended persistence-path audit (2026-12-02)

- The production Fly configuration in `fly.toml` starts
  `postgres_main:app` and `app.workers.postgres_worker`. Public search is
  served by `app.api.catalog_search` and requires PostgreSQL. The old
  `backend/main.py` / `catalog_engine.py` SQLite application is not the
  configured production entrypoint; it remains a compatibility surface used
  by scripts, diagnostics and the optional Next Engine shadow path. Do not
  delete it based on this configuration alone.
- Deloox, Sabina, Easycosmetic and Parfumzentrum use
  `app.workers.legacy_runtime` and the shared
  `persist_connector_record` ingestion path in the PostgreSQL worker.
  Notino is dispatched to its dedicated runtime, which still selects the
  affiliate-feed connector. Bplatz has a separate adapter for the isolated
  pilot/compatibility path; its PostgreSQL worker uses the shared connector
  route where configured.
- Both reviewed verified-GTIN backfill scripts can write PostgreSQL when
  explicitly run with `--apply`. They previously staged/promoted rows without
  consistently linking a StoreProduct. The feature branch now upserts and
  links StoreProduct in both the Notino and Bplatz apply paths. Bplatz identity
  is derived only from external ID, SKU or product URL; GTIN is never used as
  retailer listing identity.
- The Notino backfill has a new SQLite-isolated regression test that exercises
  all four reviewed GTIN promotions and checks StoreProduct links on
  IngestionRaw and Offer. The test is added to the offline workflow.
- The Bplatz legacy SQLite catalog stores product observations in its own
  `store_products` / `store_product_variants` tables. This is a separate
  legacy schema, not the PostgreSQL `StoreProduct` entity. The current
  production Fly process configuration does not launch `backend/main.py`;
  retain the SQLite path as compatibility code until all static and runtime
  callers are mapped.
- The common refresh persistence service now links each new refresh
  `IngestionRaw` observation to the existing StoreProduct (or upserts it
  from the Offer's retailer external ID), and keeps the Offer's
  `store_product_id` aligned. A regression test covers the refresh linkage.

No backfill was executed with `--apply`; no production or pilot database was
changed. GitHub Actions results remain unverified until a run is returned.


## CI workflow installation (2026-12-02)

The isolated offline GitHub Actions workflow is now present on `main` via
PR #1054 (squash merge commit `888d0dbae80a12ea80647796c92a4f3a236807a9`).
It runs compile checks and the focused Notino, dispatcher, StoreProduct,
ingestion, refresh and verified-GTIN backfill tests. The workflow uses
`PYTHONPATH=backend` and makes no API.SH calls.

The merge of the workflow definition does not itself prove the feature-branch
tests passed. Trigger and inspect a fresh PR run for this branch; report the
actual run conclusion and individual test results. Keep the connector
unregistered and production unchanged regardless of CI result.


## Offline CI retrigger (2026-12-02)

A documentation-only commit was added after the offline workflow became
available on `main`, to produce a fresh push event on this feature branch.
This is a CI trigger only: it does not alter connector behavior, runtime
registration, freshness validation, database state, workers, or deployment.
The test outcome remains unverified until the corresponding GitHub Actions
run completes and its logs are inspected.


## Offline CI result (2026-12-02)

GitHub Actions workflow_dispatch run #40 completed successfully on feature
branch commit `b08edfe563c094d66a98d7ab12f83d2051cd0b85`.

- Run: https://github.com/dalexmon81/ScentHunter/actions/runs/46945142608
- Job `offline-tests`: success.
- Dependency installation: success.
- `compileall`: success.
- Focused pytest command: **42 passed, 7 subtests passed**.
- No API.SH live calls, database writes, worker starts, migrations or deploys
  were part of this workflow.

This verifies only the listed offline test scope at this commit. It does not
verify PostgreSQL integration, live API.SH behavior, provider freshness
semantics, or production runtime activation.


## Extended offline CI and timestamp-provenance verification (2026-12-02)

The expanded combined offline workflow was executed for PR #1053 at the merge
ref containing feature head `1ba22d1` and main base `888d0db`:

- PR run: https://github.com/dalexmon81/ScentHunter/actions/runs/46950123626
- Job `offline-tests`: success; dependency installation and compile checks passed.
- Combined pytest result: **59 passed, 7 subtests passed**.
- The Bplatz persistence suite was also run independently:
  https://github.com/dalexmon81/ScentHunter/actions/runs/46950116125
  and again at merge commit `17f4ce7`:
  https://github.com/dalexmon81/ScentHunter/actions/runs/46950367580
- Both standalone Bplatz runs passed; the latest standalone output reported
  **17 passed**. The combined PR run also included that same Bplatz test file.

Timestamp contract confirmed in the API.SH adapter:

- API.SH `fetched_at` is retained only as `provider_fetched_at` provenance.
- `source_updated_at` remains explicitly `None`; it is not synthesized from
  provider retrieval time.
- The shared Notino FR ingestion and offer-promotion gates still require a
  retailer-supplied `source_updated_at`. Therefore API.SH records remain
  blocked from publication until a reviewed provider-specific freshness
  contract is designed. Do not weaken the gate or map provider time into the
  retailer timestamp.
- An additional offline regression assertion now checks that parsing
  preserves `provider_fetched_at` and leaves `source_updated_at` unset.
  This latest assertion still requires its own fresh CI run.

No live API.SH request, API key, production database write, worker activation,
migration or deployment was performed.
