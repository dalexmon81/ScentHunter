# Follow-up — 4 December 2026

The Notino findings below describe the state observed on 3 December 2026.
PR #1082 subsequently replaces the Catalog-First worker's CJ/VIV connector
with `app.connectors.notino_public.NotinoPublicStorefrontConnector`. The
registry, worker, canonical ingestion/promotion, refresh, and catalog-search
paths now use direct public-page observations. The old feed parser remains only as isolated legacy/test code. The manual
bootstrap, GTIN backfill and feed-ingestion scripts are disabled, and the
scheduled/manual CJ import workflow has been removed from this PR branch.

This is a code-path migration, not proof of permission from Notino. Public
storefront access remains subject to the retailer's terms, robots rules, and
any technical restrictions. The direct connector does not use login, proxies,
or anti-bot workarounds and fails closed on blocked requests. Written
commercial/technical approval and live end-to-end acceptance remain open.

**Coverage limitation:** the direct connector currently starts from 29 bounded
category/brand seed queries and indexes the product results exposed by those
search pages. This is broader than the initial five-query pilot, but it does
not prove exhaustive Notino.fr catalog coverage. Confirmed search-page
pagination, repeatable market coverage and live freshness checks are still
required before declaring Notino production-complete.

---

# Phase 1 — repository audit addendum (2026-12-03)

**Audited base:** `main` at `888d0dbae80a12ea80647796c92a4f3a236807a9`  
**Audit branch:** `phase1-repository-audit`  
**Scope:** read-only repository inspection plus a small additive improvement to the static import-graph audit. No application runtime, database, worker, secret, or deployment changes.

## 1. Repository structure

The repository tree contains 470 entries (files and directories). The backend is split between the current Catalog-First PostgreSQL application and retained legacy/transition components.

Current application boundaries under `backend/app/`:

| Area | Canonical responsibility |
|---|---|
| `api/` | FastAPI routes and HTTP contracts |
| `catalog/` | Canonical catalog normalization |
| `connectors/` | Retailer connector contract and transport/parser adapters |
| `discovery/` | Discovery candidate dispatch and pagination |
| `extraction/` | Fetch of a known retailer product and observations |
| `matching/` | Canonical PostgreSQL matching and explicit legacy fallback |
| `models/` | SQLAlchemy persistence models |
| `offers/` | Ingestion, validation, matching evidence and offer persistence |
| `pricing/` | Offer refresh and price history |
| `repositories/` | Transaction-scoped persistence/query interfaces |
| `search/` | Read-only catalog search and publication eligibility |
| `workers/` | PostgreSQL queue, worker orchestration and retailer runtimes |
| `monitoring/` | Connector health and quarantine/recovery |

The active Fly configuration starts `postgres_main:app` and `app.workers.postgres_worker`. It does not start `backend/main.py`, `backend/offer_engine/refresh_worker.py`, or `backend/phase0_baseline_worker.py`.

## 2. Modern and legacy/transition components

### Active PostgreSQL path

- API: `backend/postgres_main.py`
- HTTP catalog routes: `backend/app/api/catalog_search.py`
- Worker: `backend/app/workers/postgres_worker.py`
- Queue: `backend/app/workers/postgres_queue.py` and `backend/app/workers/queueing.py`
- Retailer worker orchestration: `backend/app/workers/legacy_runtime.py` and `backend/app/workers/notino_runtime.py`
- Shared persistence: `backend/app/offers/`, `backend/app/pricing/`, `backend/app/repositories/`

The word `legacy` in `legacy_runtime.py` and `legacy_scrapers.py` describes reuse of proven retailer parsers; it does not mean these adapters are unused. The PostgreSQL worker calls this adapter layer for active retailer work.

### Retained legacy and transition path

- `backend/main.py`: older FastAPI application, compatibility/admin routes, old catalog and matching entry points.
- `backend/catalog_engine.py`: large SQLite-backed catalog/discovery/hydration implementation still called by legacy routes, diagnostics and compatibility paths.
- `backend/product_matcher.py`: old product matcher; currently imported by the legacy `main.py` path and retained tests.
- `backend/product_catalog.json` and `backend/family_registry.json`: migration/fallback/compatibility inputs; not disposable.
- `backend/scenthunter_next_engine/`: matching, normalization, catalog repository, offer aggregation, migration/preflight/audit and shadow/compatibility functions.
- `backend/offer_engine/refresh_worker.py`: separate opt-in refresh path; not configured as a Fly process.
- `backend/phase0_baseline_worker.py`: legacy SQLite baseline worker; not configured as a Fly process.

## 3. Required dependency findings

### `backend/main.py`

Confirmed direct dependencies include:

- `product_matcher.ProductMatcher`
- `catalog_engine` search, discovery, refresh, status, sync and DB helpers
- `app.api.catalog_search` router
- Optional `scenthunter_next_engine.runtime.mount_next_engine`, gated by environment settings

It also retains legacy route/diagnostic and background-loop code. It is not the Fly production entry point. Keep it until compatibility routes, external callers and tests are fully mapped.

### `backend/catalog_engine.py`

Confirmed responsibilities and dependencies include SQLite catalog storage, discovery/hydration, retailer URL admission, parsing helpers, background work and compatibility functions. It is referenced by `main.py`, `catalog_family_coverage.py`, Next Engine shadow/diagnostic code, Notino feed helper paths, scripts and tests.

It also calls into the Notino affiliate-feed module for canonical/affiliate URL validation. Do not delete or broadly refactor this module in Phase 1.

### `backend/product_matcher.py`

The current static dependency map identifies the legacy `main.py` path and tests as consumers. The active PostgreSQL matcher is `app.matching.canonical_matching`; the Next Engine fallback remains behind `app.matching.legacy_fallback`. The old matcher must remain until output parity and all runtime callers are proven.

## 4. Next Engine, Offer Engine and retailer scrapers

### Next Engine

The package is not one single active application runtime. It contains:
- canonical identity/matching and normalization components;
- catalog repository and supplemental catalog data;
- offer normalization and aggregation;
- migration planning, preflight and identity audits;
- shadow/preview and compatibility runtime;
- recovery and diagnostic utilities.

It remains referenced by the explicit legacy matching fallback, operational scripts, migration/audit tooling and the Offer Engine worker. Keep the package; retire individual paths only after caller and behavior replacement evidence.

### Offer Engine

The repository currently contains `backend/offer_engine/refresh_worker.py`. It uses Next Engine's catalog repository and a separate refresh execution/persistence route. It refuses automatic schema migration and is disabled unless `SCENTHUNTER_OFFER_ENGINE_REFRESH_WORKER_ENABLED=1`. It is not in `fly.toml`; do not confuse it with the active PostgreSQL queue worker.

### Scrapers

The retailer-specific parser modules remain the source of HTML/source interpretation. The PostgreSQL connector adapter `app.connectors.legacy_scrapers` maps retailer slugs to these parser modules and is called by `app.workers.legacy_runtime`.

Therefore Bplatz, Deloox, Sabina, Easycosmetic, Parfumzentrum, Orioudh, ParfumCity and PerfumeMarket scraper code is not safe to remove merely because the newer PostgreSQL architecture exists. Notino's authorized CJ/VIV feed adapter is also still used by the current Notino worker path; do not disable it until a replacement passes complete live acceptance.

## 5. Duplicate implementation review

The review distinguishes duplicate paths from duplicate implementations.

Several old `app.services.*` modules are deliberate compatibility re-export shims, for example:
- `app.services.canonical_matching` → `app.matching.canonical_matching`
- `app.services.offer_refresh` → `app.pricing.offer_refresh`
- `app.services.ingestion_persistence` → `app.offers.persistence`
- `app.services.connector_ingestion` → `app.offers.ingestion`
- `app.services.connector_health` → `app.monitoring.connector_health`

These shims preserve import compatibility and should not be treated as duplicate business logic. New code should import from the canonical destination; remove a shim only after repository-wide and runtime caller checks show it is no longer needed.

The two generations of catalog/matching code are overlapping in purpose but are not proven behaviorally interchangeable. They are not safe to consolidate by filename or similarity alone.

## 6. Circular import audit

The existing AST import-graph tool previously recorded local import edges but did not calculate cycles. This PR adds a strongly-connected-component check and tests for multi-module and self-import cycles.

Latest Phase 1 import-graph CI result on PR #1056:
- 206 backend Python modules scanned
- 0 Python syntax errors
- 0 unresolved relative imports
- 1 circular-import component detected:
  - `catalog_engine`
  - `scrapers.notino.affiliate_feed`

This is a **deferred mutual dependency**, not a confirmed import-time crash:
- `catalog_engine._notino_variant_url()` imports URL-validation helpers from `scrapers.notino.affiliate_feed` inside the function.
- `affiliate_feed._persist_staged_offers()` imports `catalog_engine.DB_PATH` inside the function.
- `affiliate_feed.search_feed()` imports `catalog_engine.db` and `_notino_variant_url` inside the function.

The cycle is real at the module dependency level, even though the imports are function-local. Recommended later extraction: move the shared Notino URL/SQLite boundary into a small neutral module, then test feed import, search and persistence behavior before changing either caller. This PR reports the cycle; it does not attempt that risky legacy refactor.

Static AST analysis does not capture dynamic imports, runtime plugin loading or all environment-dependent execution paths.

## 7. Diagnostic and operational tools

Diagnostics are already separated from the production application under:
- `tools/diagnostics/`
- `tools/debug/`

Additional operational and migration scripts live under `backend/scripts/` and `backend/scenthunter_next_engine/*_cli.py`, audit, recovery and preflight modules. These are not automatically dead code. Scripts with `--apply`, explicit confirmation variables or production credentials require their own safety review before execution.

## 8. Decisions: keep, complete, retire progressively

| Component | Decision | Exit condition |
|---|---|---|
| `postgres_main.py`, `app/api`, PostgreSQL worker/queue | Keep as active path | Maintain API/queue regression tests |
| `app/catalog`, `matching`, `offers`, `pricing`, `repositories`, `models` | Keep and complete incrementally | Preserve one canonical implementation per domain |
| `app.services.*` re-export shims | Keep for now | Remove only after all import/runtime callers are zero |
| `main.py`, `catalog_engine.py`, `product_matcher.py` | Keep as compatibility/legacy | Route parity, caller inventory and rollback evidence |
| `scenthunter_next_engine/` | Keep; progressively separate responsibilities | Replace each consumer and compare matching/offer results |
| `offer_engine/refresh_worker.py` | Keep isolated and disabled by default | Prove no schedule/deployment/caller and compare refresh output |
| `scrapers/*` | Keep; adapt through connector contract | Per-retailer acceptance before replacing parser |
| `product_catalog.json`, `family_registry.json` | Preserve as migration/fallback inputs | Reconcile identities/counts/hashes and prove fallback removal |
| `tools/diagnostics`, `tools/debug`, scripts | Keep; classify read-only vs write-capable | Retire only with documented replacement and operational sign-off |
| Notino feed ↔ catalog engine mutual dependency | Complete later | Extract shared boundary and pass feed/parser/persistence regressions |

## 9. Verification and safety

PR #1056 adds only:
- cycle detection to the read-only AST import graph tool;
- unit tests for multi-module and self-import cycles;
- cycle reporting in the Phase 1 workflow;
- this audit addendum.

Latest CI on the corrected PR head:
- Phase 1 import graph: success; artifact uploaded.
- Hydration queue and search regressions: success (25 tests).
- Next Engine shadow/integration contract: success, including read-only catalog smoke and preflight.

No legacy module was deleted or moved. No production database, worker, secret, Fly configuration, deployment or retailer schedule was changed. PR #1056 remains a draft and unmerged.


## 10. Cross-check against the repository's earlier Phase 1 maps

The repository already contains `docs/PHASE_1_STRUCTURE_MAP.md` and `docs/PHASE_1_LEGACY_DEPENDENCY_MAP.md` on the audited base. This addendum supplements those documents; it does not replace their extraction history or earlier characterization-test evidence. Their older static-graph snapshot (191 modules / 447 local edges) was generated from a different commit and must not be numerically compared as if it were the same tree as this run (206 modules).

A closer read of the current Notino path confirms these distinct layers:

1. `app.workers.notino_runtime` owns the queue handlers and persistence orchestration.
2. `app.connectors.notino_feed.NotinoAffiliateFeedConnector` adapts feed records to the shared connector contract.
3. `backend/scrapers/notino/affiliate_feed.py` owns the authorized XML feed parsing/transport and still contains legacy SQLite helper paths.
4. `app.matching.legacy_fallback` isolates the transitional Next Engine matcher, loaded from `product_catalog.json`.

The active worker's Notino adapter imports the feed parser directly. The circular static dependency is specifically in legacy helper paths inside `affiliate_feed.py` and `catalog_engine.py`, not proof that the active PostgreSQL API or worker startup currently crashes. Any future extraction should split pure XML/feed parsing from the legacy SQLite helper functions, preserve source timestamps and affiliate URL validation, and retain the current connector interface. It must be validated against `backend/tests/test_notino_affiliate_feed.py`, `backend/tests/test_notino_links.py`, `tests/test_notino_authorized_feed.py`, `tests/test_notino_search_adapter.py` and the current worker contract tests.

## 11. Final PR-head verification

After the documentation was added, the latest PR head was `1ee9e81989d4cb410eb249f2068014588c174be2`. GitHub reported these relevant checks completed successfully:
- `import-graph`
- `Hydration queue and search regressions`
- `next-engine-shadow-tests`
- `parser-regression`

The Netlify preview checks completed with neutral conclusions; they are not backend test failures. PR #1056 remains open, draft, and unmerged. The base `main` SHA remained `888d0dbae80a12ea80647796c92a4f3a236807a9` at the time of verification.
