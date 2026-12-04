# Phase 10 — observability and quality runbook

Updated: 2026-12-04

## Current signals

ScentHunter has several read-only operational signals. Use them together; no single counter proves a retailer is healthy.

| Signal | Source | Meaning |
|---|---|---|
| Catalog counts and publishable offers | `GET /api/catalog/status` | Canonical catalog size and offers that pass the public 24-hour freshness and validation gate |
| Store status, failure streak, last sync | Authenticated `GET /admin/phase0/postgres-baseline` | Active/quarantined state and last successful connector sync |
| Queue stage/status counts | Authenticated Phase 0 baseline | Backlog by ingestion stage and state |
| Runs, discovery volume, created/updated/rejected offers | `python scripts/ingestion_coverage_report.py --hours 168` | Per-store ingestion outcome in a bounded time window |
| Raw rows by status and unresolved reasons | Same coverage report | Separates unmatched/pending rows from promoted/rejected rows |
| Offer freshness | Same coverage report and public catalog status | Splits active offers into captured within 24 hours and older than 24 hours |

The Phase 0 baseline endpoint requires `SCENTHUNTER_BASELINE_TOKEN` and enforces a PostgreSQL read-only transaction. Do not expose its response publicly or commit raw snapshots. It contains offer-level operational data.

## Coverage report metrics

The report is read-only. It does not call retailers, enqueue jobs, change store state, promote records or relax the public publication gate.

- `run_success_rate`: completed runs divided by all runs in the selected window.
- `run_failure_rate`: failed runs divided by all runs in the selected window. Partial runs remain a separate count.
- `raw_promoted_rate`: promoted raw rows divided by all raw rows created in the selected window.
- `active_offers_fresh_24h`: active offers captured between now minus 24 hours and now.
- `active_offers_stale_24h`: active offers outside that freshness window.
- `last_successful_sync_age_seconds`: age of the last successful connector sync, if one exists.
- `products_discovered_per_hour` and `offer_events_per_hour`: database event counts divided by the selected window. These are not HTTP request rates or latency measurements.
- `latest_run.error_count`: number of errors only. Error text is intentionally omitted to avoid leaking upstream URLs, payload fragments or credentials.

A zero denominator is reported as `null`, not as a misleading 0% success rate.

## Operator response

### A store is quarantined or has a rising failure streak

1. Read the store's `status`, `consecutive_failures`, `last_successful_sync_at` and most recent ingestion run.
2. Check whether failures are isolated to one retailer or affect several stores. A multi-store failure may indicate a shared database, network or deployment issue.
3. Inspect the connector's structured failure category and its upstream status/rate-limit behavior through the protected operator channel. Do not paste raw payloads, authorization headers, DSNs or signed URLs into issues or logs.
4. Keep the store quarantined while the cause is unresolved. A successful ping alone is not evidence that product parsing, price, currency, stock and canonical matching work.
5. After a bounded read-only smoke test and a verified successful ingestion, an authorized operator may use the explicit reinstatement path. The worker must never auto-unquarantine a store.

The current connector-health policy quarantines after five consecutive connector-wide failures. This is an existing code policy, not a universal threshold for every alert.

### Active offers are stale

1. Compare `active_offers_stale_24h` with `active_offers_fresh_24h` by store.
2. Check the last successful sync and recent run statuses. Distinguish no scheduled run, a failed run, an empty discovery result, and records rejected by validation/matching.
3. Inspect rejection reason counts and queue backlog. Do not treat a high discovery count as proof of publishable offers.
4. Keep the 24-hour publication gate intact. Never refresh timestamps artificially or republish an old feed price as current.
5. After a successful refresh, verify the exact product variant, explicit currency, availability, URL and captured timestamp through catalog status/search.

### Rejections or unmatched rows rise

1. Compare products discovered, offers created/updated/rejected and raw rows by status.
2. Group by bounded rejection reason; identify whether the issue is source data, currency/availability evidence, variant identity or a parser regression.
3. Preserve unresolved and ambiguous records for review. Do not lower matching thresholds or auto-promote uncertain candidates to improve counts.
4. Re-run only a bounded, idempotent job after the cause is fixed.

### Search or API is unavailable

1. Check `GET /health` for process health.
2. Check `GET /api/catalog/status` for database-backed catalog status.
3. If process health passes but catalog status fails, investigate database connectivity, schema revision and database permissions.
4. Do not start retailer discovery from a search handler as a workaround.

## Known gaps — Phase 10 is not yet complete

The current repository has read-only counts, per-store ingestion reports, persisted connector failure streaks and quarantine behavior. This PR improves those existing reports; it does not claim a full observability stack.

Still missing or not yet evidenced:
- a maintained operator dashboard with historical trends;
- automated alert delivery and tested escalation/ownership;
- request-level search latency percentiles (p50/p95/p99);
- connector request counts, latency percentiles, timeout/rate-limit rates and throughput measured at the network boundary;
- calibrated per-store freshness and failure alert thresholds based on measured schedules and baselines;
- an on-call ownership map and tested incident/rollback exercises.

Do not add a metrics vendor, Redis, Celery or a second queue just to fill these gaps. First establish baselines and instrument the existing PostgreSQL worker/API boundaries. Until then, treat the report as a diagnostic snapshot, not a complete dashboard or alerting system.
