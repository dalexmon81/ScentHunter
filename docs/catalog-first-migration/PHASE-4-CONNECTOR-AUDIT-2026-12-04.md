# Phase 4 — Universal retailer connector audit

Date: 2026-12-04  
Audit base: `main` at `edff30b2a9109ca5384903f18126df80cb1fe16f`  
Scope: read-only review of connector interfaces, retailer adapters, worker dispatch, provenance, and Bplatz persistence boundaries.

## Executive result

Phase 4 is **partially implemented**. The repository already has a provider-neutral `StoreConnector` abstract class and adapters for the authorized Notino CJ/VIV feed and the existing legacy scrapers. Rebuilding these components would duplicate working code and risk regressions. The work should consolidate selection, pagination, provenance, timeout/error semantics, and persistence routing while retaining each retailer parser.

## Existing implementation

- `backend/app/connectors/base.py`: `StoreConnector`, `DiscoveredProduct`, and `ConnectorValidation`; it declares all seven requested operations: `discover_products`, `fetch_product`, `fetch_offers`, `fetch_price_and_stock`, `parse_raw`, and `validate_offer` (plus the constructor contract).
- `backend/app/connectors/legacy_scrapers.py`: one thin adapter around existing parser modules. It currently maps Bplatz, Belgian Deloox, Sabina, Easycosmetic DE, Parfumzentrum DE, plus other legacy stores. Retailer-specific parsing remains in `backend/scrapers/*`.
- `backend/app/connectors/notino_feed.py`: separate Notino connector for the authorized CJ/VIV XML feed. It preserves the feed's source timestamp, raw XML, product ID, currency, and affiliate URL.
- `backend/app/offers/ingestion.py`: shared staging, normalization, canonical matching, validation, and offer promotion for generic connector records.
- `backend/app/offers/bplatz_adapter.py`: dedicated Bplatz persistence path with canonical-first matching, guarded legacy fallback, GTIN evidence, staging, and strict promotion checks.
- `backend/app/workers/legacy_runtime.py` and `backend/app/workers/notino_runtime.py`: separate worker paths, with Notino routed separately.
- `backend/app/discovery/dispatch.py`: common queue dispatch and page continuation.

## Retailer mapping found

| Retailer | Current connector/parser path | Audit observation |
|---|---|---|
| Notino FR | `NotinoAffiliateFeedConnector` → `scrapers/notino/affiliate_feed.py` | Authorized CJ/VIV feed path; API.SH remains unregistered and must not be activated by this phase without separate approval. |
| Deloox BE | `LegacyScraperConnector("deloox")` → `scrapers/deloox/scraper.py` | Belgian storefront restriction is explicit in store-slug mapping and scraper logic. |
| Sabina | `LegacyScraperConnector("sabina")` → `scrapers/sabina/scraper.py` | Existing multi-path search/parser retained; store seed and source currency evidence remain gates. |
| Easycosmetic DE | `LegacyScraperConnector("easycosmetic")` → `scrapers/easycosmetic/scraper.py` | German storefront host/variant rules are explicit. |
| Parfumzentrum DE | `LegacyScraperConnector("parfumzentrum")` → `scrapers/parfumzentrum/scraper.py` | Existing search/sitemap and product parser retained. |
| Bplatz | `LegacyScraperConnector("bplatz")` → `scrapers/bplatz/scraper.py`; dedicated `persist_bplatz_record` also exists | Two persistence/worker integration paths need explicit reconciliation before routing changes. |

## Gaps and risks to resolve

### 1. Connector registry and persistence strategy are split

Notino is selected in its own worker runtime; other stores use `connector_key_for_store_slug` and `build_legacy_connector`. Bplatz is present in the legacy connector map, while its dedicated persistence function is separately called from the legacy catalog hydration path. The generic legacy fetch handler currently calls `persist_connector_record`. Before unifying dispatch, we must prove which Bplatz path is authoritative for each job and prevent a generic route from bypassing `persist_bplatz_record` safeguards.

**Required design:** one registry resolves a store slug to a connector plus an explicit ingestion/persistence strategy. Bplatz must resolve to its dedicated persistence strategy while continuing to use its own scraper/parser.

### 2. Pagination has an implicit, numeric cursor contract

`discover_products(cursor, limit)` returns only a sequence. Both the legacy adapter and Notino feed adapter interpret cursors as numeric offsets. `dispatch_discovered_products` infers the next cursor when the returned page length equals `limit`. This does not represent provider-owned opaque cursors or a provider's explicit end-of-page signal.

**Required design:** preserve the current method for compatibility while adding a typed page result (items, next cursor, has-more/continuation state). Keep provider cursors opaque. Add regression tests for empty pages, short pages, full pages, repeated cursors, and Shopify variant IDs.

### 3. `fetch_offers` is declared but not a first-class worker stage

The extraction boundary currently calls `fetch_product`; the generic fetch worker does not consume a distinct offer collection. Define whether a product can yield zero, one, or multiple sellable offers and ensure the worker stages each one without collapsing distinct SKU/variant identities.

### 4. Provenance is retained but not fully standardized

Raw records and retailer-specific source labels are retained. Notino and legacy adapters expose currency evidence and timestamps differently. The shared contract has no typed provenance envelope covering retailer/provider, source URL, retrieval timestamp, retailer update timestamp, currency evidence, and raw payload reference.

**Required design:** add a backward-compatible provenance structure. Never substitute provider retrieval time for retailer source-update time. Never treat a default currency as explicit source evidence.

### 5. Timeouts and errors are adapter-specific

The adapters translate selected request failures into `ConnectorUnavailable`, and Deloox has a bounded discovery deadline. The base contract does not define a shared timeout/deadline policy. A thread-backed scraper call may continue after an async caller times out, so cancellation must not be mistaken for transport termination.

**Required design:** standardize error categories and bounded operation budgets at the orchestration boundary; retain retailer-specific timeout values and retry-after evidence. Do not retry configuration errors or identity/validation failures as if they were transient outages.

### 6. Validation and source authorization are separate concerns

The common validator checks absolute HTTP(S) URL, positive finite price, three-letter uppercase currency, and explicit stock state. Additional ingestion gates enforce explicit currency evidence and Notino freshness. The common validator does not itself prove that a source/storefront is authorized or that a timestamp is fresh.

**Required design:** a source-policy/authorization registry and per-retailer acceptance evidence. Keep authorization separate from parsing and offer validation. Notino API.SH remains blocked pending freshness, identity coexistence, and commercial/legal review documented in `docs/notino-apish-provider.md`.

### 7. External identifiers must remain opaque

Existing adapters use different identifiers: Notino feed IDs, product URLs for several legacy scrapers, and Shopify variant IDs encoded into the URL query for selected stores. Bplatz has its own retailer-ID extraction and normalization. The universal layer must not lowercase, trim leading zeroes from, or otherwise rewrite retailer identifiers beyond explicit whitespace validation and the existing canonical ID contract.

## Phase 4 implementation sequence

1. Add a compatibility-preserving connector registry that returns both connector and persistence strategy.
2. Extend the base contract with typed discovery-page and provenance models without breaking existing adapters.
3. Adapt the current Notino and legacy adapters to the page/provenance models while preserving their parsers and source-specific identity rules.
4. Route Bplatz through the common connector interface but its dedicated persistence strategy; add tests proving canonical-first matching, no ambiguous fallback, explicit currency, and existing opt-in boundaries remain intact.
5. Make worker orchestration consume the common discovery/fetch/offer/refresh stages, with bounded timeouts and normalized error classification.
6. Add per-retailer fixture/contract tests and run the full existing regression suites.
7. Validate source authorization evidence and operational readiness separately; do not enable new providers or deploy during implementation.

## Acceptance criteria

- All six named retailers resolve through one registry and the same connector contract.
- Existing retailer parsers remain unchanged unless a proven adapter defect requires a narrow fix.
- Pagination/cursors are lossless and provider-compatible.
- Raw source payload and provenance survive through staging and refresh.
- External product and variant identifiers remain stable and distinct.
- Timeouts, transient errors, permanent errors, and validation failures are classified consistently.
- Bplatz uses the common connector boundary without bypassing its dedicated persistence protections.
- Notino continues to use its currently approved feed path; API.SH is not activated by implication.
- Tests prove no retailer search occurs from user-facing catalog search and no connector writes directly to the canonical database.
- No production deployment, production database write, secret/config change, or worker activation is part of this phase unless separately authorized.

## Safety note

This audit made no code, database, secret, deployment, or worker-runtime changes. It does not certify live production behavior or the legal authorization of any source beyond the existing documented Notino CJ/VIV feed authorization.
