# Phase 3 — Product normalization contract (v2)

## Identity boundaries

- A retailer product is identified only by the pair `(store_id, external_product_id)`.
- A retailer ID is opaque, case-sensitive and preserves leading zeroes. It is not parsed as a GTIN and must never be used outside its retailer namespace.
- A GTIN/EAN is a GS1 trade-item identifier for a packaged trade item. It is evidence for a canonical variant, not a universal retailer-product ID.
- GTIN evidence must retain the original source value, source/provenance and verification status in `product_variant_gtins`. Invalid or unverified evidence must not be promoted to verified automatically.
- Multiple canonical targets for one GTIN are ambiguous. A metadata conflict blocks the match even when the check digit is valid.

## Text and market normalization

The shared normalizer applies Unicode NFKC/casefold, accent folding, punctuation normalization and whitespace collapse. It is locale-neutral at the token level so the same product can be recognized across Luxembourg, Belgium, France, Germany, Italy and the Netherlands.

Explicit concentration aliases include:
- EDP / Eau de Parfum / Italian `acqua di profumo` → `edp`
- EDT / Eau de Toilette / Italian `acqua di toilette` → `edt`
- EDC / Eau de Cologne / Italian `acqua di colonia` → `edc`
- Extrait de Parfum / Extrait / Italian `estratto di profumo` / German and Dutch `parfum extrakt|extract` → `extrait`
- Parfum and Eau Fraîche remain distinct concentration classes.

Generic words such as `eau` and `de` are not globally removed from fragrance names. This protects names such as L'Eau d'Issey and Parfum d'Empire. Brand and fragrance alternatives must be exact curated or reviewed aliases; no substring or fuzzy alias merge is permitted.

## Volume and sellable formats

- Metric ml, cl and l values are converted to integral millilitres only when the conversion is exact.
- Ounce values are retained as unresolved size evidence. No approximate fl-oz-to-ml rounding is used for canonical matching.
- Multiple volume mentions and multipacks such as `2 x 50 ml` are unresolved as single-bottle variants.
- Tester, refill, gift set, mini and multipack are separate sellable-format signals. Missing information remains unknown; it is never treated as false.
- The current canonical variant schema has no dedicated multipack-count/package-component fields. A detected multipack is therefore held for review rather than matched to a single-bottle variant.

## Canonical key

Normalization v2 emits a deterministic, versioned key:

`v2|brand|fragrance|concentration|size_ml|tester|refill|gift_set|mini|multi_pack`

Unknown components use the literal `unknown`; explicit negative flags use their own values. Market and retailer are deliberately excluded because they do not define the underlying canonical product.

**Compatibility boundary:** Existing `product_variants.canonical_key` values are persisted data and currently have mixed historical shapes. This phase does not rewrite them or create a database migration. A future, separately reviewed migration must calculate v2 keys, report collisions, preserve old keys for audit, and only then switch uniqueness/lookup behavior.

## Matching policy

1. Normalize and checksum-validate a GTIN.
2. Check its stored provenance and verification state.
3. Reject conflicting metadata or multiple canonical targets.
4. Reuse an existing retailer-local StoreProduct association.
5. Use exact, verified retailer title aliases.
6. Use complete deterministic identity only when all required variant attributes are explicit.
7. Otherwise leave the observation unmatched for review.

No automatic canonical merges are performed by this normalizer.


## Final implementation and review record — 2026-12-04

### PR lineage
- Original PR #1058 was closed without merge because its branch was based on older main commit `ba97efb617470426520c20354e944f3173c646f7`.
- The complete Phase 3 change set was rebased and carried by PR #1060.
- The rebased head was a single commit `e51ee97b16448b222c418cc638d3e4bb9fbfb0ba`, with parent exactly equal to the then-current main base `52c976dabaaa948072af21894fc2fed7950419af`.
- PR #1060 was squash-merged as `0c819f038b2d02f97209be37210b83a770c0a1e8`. The current main history descends from that commit.
- PR #1058 itself is not an ancestor/source of the current main integration; PR #1060 is the reviewed integration path.

### CI acceptance evidence on the rebased PR head
All implementation/regression checks listed below completed successfully:
- parser-regression
- offline-tests: 64 passed, 7 subtests passed
- queue-contract
- next-engine-shadow-tests
- import-graph
- normalization: 25 passed, 12 subtests passed
- Hydration queue and search regressions
- disposable-sqlite
- postgres-schema-and-engine
- migration-roundtrip on disposable PostgreSQL 18.7; Alembic revision `0007_catalog_identity`; upgrade-twice, downgrade-preserves-history and re-upgrade-idempotent checks passed
- isolated smoke harness syntax

Netlify redirect/header/pages checks were neutral. The disposable Neon catalog status/search smoke was skipped by workflow conditions and is not counted as passing.

### Bounded Notino evidence and explicit limitations
The parser workflow reported 96 tests passed. Its read-only public Notino storefront smoke tested five queries; four returned verified offers and one returned no verified offer. The smoke reported that it did not touch a database and did not use the CJ feed. This validates a bounded parser/storefront path only; it does not certify the active Catalog-First Notino worker, production ingestion, or production search.

API.SH remains unregistered in the active Notino runtime. Provider freshness semantics, pagination/cursor handling, identity coexistence with the existing Notino feed, and commercial/legal approval remain separate gates. No API.SH worker activation is implied.

### Phase 3 acceptance assessment
The Phase 3 exit criteria in the catalog-first migration plan require deterministic/versioned normalization and golden fixtures covering aliases, accents, concentrations, sizes/formats and conflicting GTIN evidence. The rebased implementation and its normalization/matching/GTIN regression suites passed the CI checks above. Ambiguous identity and multipack cases remain unresolved for review rather than being auto-promoted.

**Implementation acceptance: PASS** for the Phase 3 normalization and canonical-identity code scope represented by PR #1060.

**Production certification: NOT CLAIMED.** The checks were isolated CI/disposable-environment tests; the Neon catalog smoke was skipped, and no production deployment, production database write, or live worker activation is evidenced by this review.

Any future rewrite of persisted canonical keys, alias promotion, or API.SH activation requires its own reviewed change, collision/evidence checks, and explicit operational approval.
