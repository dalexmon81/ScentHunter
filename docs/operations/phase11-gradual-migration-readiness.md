# Phase 11 — gradual migration readiness and production runbook

Status: **PREPARATION ONLY — production rollout is blocked**

This runbook defines the evidence and sequence required before moving ScentHunter's production traffic from the legacy runtime to the PostgreSQL catalog runtime. It does not authorize a deployment, database migration, secret change, traffic switch, or data write.

## 1. Current verified position

The repository contains two distinct application entry points:

- `backend/main.py`: legacy application with the historical catalog/runtime and compatibility routes.
- `backend/postgres_main.py`: PostgreSQL-only application. Its current health contract identifies `postgresql-catalog-only`; its public catalog search route is `/api/catalog/search`.

The reviewed Fly configuration snapshot on the Phase 7 branch declares the app process as `postgres_main:app` and the worker as `app.workers.postgres_worker`. Do not assume this snapshot is already the active production release: verify the exact deployed commit and machine configuration during the authorized preflight.

The guarded workflow `.github/workflows/scenthunter-postgres-runtime-cutover.yml` currently:
- requires the exact manual confirmation string;
- reads `SCENTHUNTER_MIGRATION_TARGET_DATABASE_URL` from a named Fly machine;
- sets `SCENTHUNTER_CATALOG_DATABASE_URL` and `SCENTHUNTER_CATALOG_REQUIRE_POSTGRESQL`;
- verifies that a production machine can connect to database `scenthunter_offerfirst`.

It does **not** deploy the application, run Alembic, verify the public API/search, compare legacy and PostgreSQL results, perform a traffic percentage switch, or execute rollback. It is a narrow secret/configuration gate, not a complete cutover procedure.

The existing `.github/workflows/scenthunter-postgres-precutover-backup.yml` is explicitly retired and fails closed. It must not be used as a backup procedure.

The existing `.github/workflows/controlled-legacy-sqlite-rollback.yml` restores the current `main` build and unsets a telemetry secret. It is not proof of a database rollback, does not restore PostgreSQL data, and must not be described as a tested PostgreSQL-to-SQLite rollback.

## 2. Hard blockers — do not start production rollout

All items below must be resolved with recorded evidence:

1. **Neon access and restore drill:** wait until the account quota is available. Create or identify a disposable clone, verify its database identity, run migration/seed/API/worker checks there, and complete a restore rehearsal. Never use production credentials for this step.
2. **PR dependency stack:** review and integrate the required code in dependency order only after the explicit Neon gate in PR #1004 is satisfied. Do not merge the stack out of order. The operations metrics/alerts work in PR #1014 is on a separate branch and must be reconciled into the final release candidate before using those metrics as rollout gates.
3. **Deployment safety:** the reviewed `main` version of `.github/workflows/fly.yml` has a push-to-main deployment path with an unconditional deploy job. Confirm the actual protected-main workflow and establish an explicit, reviewed release authorization gate before any production code changes.
4. **Store allowlist:** the reviewed `fly.toml` snapshot includes discovery configuration for diagnostic-only retailers (including Orioudh and PerfumeMarket). This conflicts with the approved production set. Remove or disable those seeds in the release candidate and prove that only Bplatz, Deloox BE, Sabina ES, Easycosmetic DE and Parfumzentrum DE can be scheduled or published. Do not activate diagnostic-only stores.
5. **Traffic control:** no verified 5/20/50/100 percent traffic-routing or shadow-read switch is present in the reviewed PostgreSQL entry point. Implement and test an explicit reversible routing mechanism before calling this a gradual migration. Do not simulate a canary by changing DNS, secrets, or machine counts.
6. **Parity evidence:** no production cutover is permitted until the old and new paths have been compared against the same fixed query set and a consistent data snapshot. Capture result coverage, variant identity, price/currency, availability, URL validity, freshness, match confidence, error rate and latency.
7. **Rollback proof:** prepare a tested rollback for the application release and a separate recovery plan for database/schema/data. A code rollback alone is not a database rollback. Verify backups and restoration from the disposable clone before authorizing production.
8. **Operational observability:** the operations summary and deterministic alerts must be available in the final candidate. Alert delivery/on-call ownership must be defined separately; API alert records alone do not notify an operator.

Until every blocker has a named owner, timestamped evidence and explicit approval, the status remains **NO-GO**.

## 3. Required preflight evidence

Collect these items without printing credentials or raw connection strings:

- Candidate Git SHA and exact PR dependency chain.
- Active Fly app/process configuration and deployed release identity.
- Confirmed PostgreSQL database identity (expected database name: `scenthunter_offerfirst`) and schema revision.
- Successful disposable-clone restore rehearsal and migration upgrade/downgrade assessment.
- Counts and reconciliation report for brands, fragrances, variants, stores, offers and ingestion jobs.
- Approved-store allowlist check, including proof that diagnostic-only stores are excluded from discovery, scheduling and publication.
- Worker health, queue age, retry/dead-letter counts and per-store last-success timestamps.
- Search parity report for a fixed, versioned query set.
- Application rollback artifact and separately tested database restore instructions.
- Named operator, decision-maker, observation window and stop authority.

Never include database URLs, tokens, credentials, customer data or unredacted retailer payloads in committed reports or workflow logs.

## 4. Staged rollout protocol — only after all hard blockers pass

The percentages below are proposed gates, not a feature currently available. They may be used only after a real routing mechanism has been implemented and independently tested.

| Stage | PostgreSQL traffic | Minimum observation | Required decision |
|---|---:|---|---|
| Shadow | 0% user traffic; 100% mirrored read-only comparisons | 24 hours and representative peak period | Parity report approved; no writes from shadow path |
| Canary 1 | 5% | 2 hours and at least 100 completed searches | No critical errors; parity and freshness within approved limits |
| Canary 2 | 20% | 4 hours and at least 250 completed searches | No regression in result correctness, latency or error rate |
| Canary 3 | 50% | 8 hours and at least 500 completed searches | Stable worker/queue and store health; operator approval |
| Full | 100% | 24-hour monitored window | Final acceptance signed; rollback remains available |

If sample volume is not reached, extend the observation window. Do not waive a gate just because the clock elapsed.

### Required comparison fields

Compare the same query, market and timestamp window on both paths:

- completed/error state and response latency;
- canonical product and variant identity (concentration, volume, tester/refill/set);
- offer count and retailer identity;
- price, currency and explicitly declared shipping;
- availability, URL validity and captured-at timestamp;
- duplicate, stale, invalid and rejected offer counts.

Differences must be categorized as expected normalization changes, known legacy defects, or unexplained regressions. Unexplained regressions block promotion.

## 5. Stop and rollback triggers

Immediately stop promotion and route new requests back to the last verified application path if any of the following occurs:

- health check or catalog status is not ready;
- database identity, schema revision or connection target differs from the approved candidate;
- any diagnostic-only retailer becomes schedulable or publishable;
- public search returns invalid URLs, currency, availability or mismatched product variants;
- unexplained parity regression exceeds the pre-approved tolerance;
- error rate or p95 latency exceeds the pre-approved baseline threshold;
- worker backlog grows continuously, jobs remain stuck, or approved connectors enter quarantine unexpectedly;
- operations metrics or alerts are unavailable during the observation window.

The exact numeric error-rate, latency and parity tolerances must be calculated from the Phase 0 baseline and approved before the canary. Do not invent thresholds after a release starts.

Rollback sequence, when explicitly authorized:

1. Stop increasing traffic and disable the new-path routing switch.
2. Confirm traffic is served by the last verified application release.
3. Keep PostgreSQL data intact; do not drop tables, reverse migrations or delete queue rows as an improvised rollback.
4. Pause or isolate writers only through a separately reviewed, tested procedure to prevent dual-writer conflicts.
5. Reconcile jobs and offers created during the observation window.
6. If database recovery is required, restore the verified backup into a separate recovery target first and validate it before any production endpoint is redirected.
7. Record the incident, release SHA, timestamps, queue state and reconciliation outcome.

## 6. Single-writer and data reconciliation rules

- One authoritative writer per entity/table at all times.
- Shadow comparison must be read-only; it must not enqueue ingestion, refresh prices, publish offers or mutate match decisions.
- Do not run legacy and PostgreSQL ingestion workers as concurrent writers for the same retailer/catalog.
- Preserve source IDs and mapping evidence. Never infer that two offers are identical from display title alone.
- Reconcile queue jobs by stable job identity/dedupe key and explicit status; do not blindly replay completed jobs.
- Preserve raw ingestion evidence under existing retention/access controls.

## 7. Acceptance record

Production rollout remains blocked until this record is completed and reviewed:

- Candidate SHA:
- Approved PRs and merge order:
- Disposable clone ID (non-secret identifier only):
- Restore rehearsal run/link:
- Schema revision:
- Baseline report:
- Store allowlist report:
- Shadow parity report:
- Routing-switch test:
- Application rollback test:
- Database restore test:
- Canary observations and operator decisions:
- Final approver and timestamp:

**Current decision: NO-GO.** As of this document, Neon-dependent checks are intentionally not run, production cutover is not authorized, and no production state has been changed.
