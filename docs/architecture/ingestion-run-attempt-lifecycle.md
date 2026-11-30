# Ingestion run and retry-attempt lifecycle

Status: Proposed design; no runtime behavior changed.

Parent work: PR #1021 (ingestion event replay idempotency), which itself depends on PR #1020 (PriceHistory idempotency).

## 1. Current verified behavior

The current worker handlers accept `job_id`, and the persistence path uses it for ingestion-event idempotency. However:

- `start_ingestion_run(session, store_id=...)` creates a new `IngestionRun` without storing a queue job identifier or attempt number.
- Legacy and Notino discovery/fetch/refresh handlers all create a fresh run for each handler execution.
- Celery tasks pass `self.request.id` to handlers but do not pass `self.request.retries`.
- SQLite and PostgreSQL workers log the queue row's `attempts`, but call handlers with only the job ID.
- `record_ingestion_progress` adds counters directly to the run. There is no distinction between first-time business effects and a replay that reuses already-persisted evidence.
- `DiscoveryRun` and `ExtractionRun` are linked to an individual `IngestionRun`, so their current natural meaning is execution telemetry, not a deduplicated business event.

Consequently, a retry can create another run and report counters that describe what the handler observed on that attempt, not necessarily new catalog effects. Aggregating these counters across attempts would overstate activity.

## 2. Required semantic separation

Keep three concepts distinct:

1. **Queue job** — the logical scheduled/queued unit. Its stable identifier is the queue/Celery task ID.
2. **Execution attempt** — one actual handler execution, including retries and stale-job recovery. It has an attempt number and its own start/end/status/error telemetry.
3. **Business observation/effect** — a retailer observation or catalog mutation. Its idempotency boundary remains the ingestion event key, not the execution attempt.

A retry is a new attempt of the same logical job. It is not automatically a new business observation. A later scheduled refresh is a new logical job and may legitimately create a new observation even if the price is unchanged.

## 3. Proposed data contract

Add nullable fields to `ingestion_runs` in a new migration:

- `job_id`: stable queue/Celery logical job identifier; nullable for manual/legacy callers.
- `attempt_number`: positive integer, nullable for legacy/manual callers until their caller contract is explicit.
- Unique constraint on (`job_id`, `attempt_number`) only where both values are non-null (partial unique index on PostgreSQL and SQLite).

Do not put a unique constraint on `job_id` alone: multiple execution attempts must be retained.

Extend `start_ingestion_run` with optional `job_id` and `attempt_number`; preserve existing callers by keeping both optional. Reject invalid attempt numbers and conflicting duplicate attempt creation. Do not silently return an already-finished attempt as if it were running.

Propagate attempt number consistently:
- Celery: `self.request.retries + 1`.
- SQLite/PostgreSQL queue: use the claimed row's attempt counter. Verified in both current queue implementations: claim increments `attempts` from 0 to 1 before returning the claimed job, so the handler receives a one-based attempt number. Stale recovery returns the same logical row to `queued`; the next claim increments the counter again.
- Handler signatures: optional `attempt_number`; existing direct callers remain compatible.

## 4. Counter semantics

Keep the existing counters explicitly **attempt-scoped**. They describe what happened during that execution, not a globally deduplicated total.

Add separate effect counters only if a concrete reporting consumer requires them. Such counters must be incremented only when the persistence layer reports a newly applied effect, never merely because a handler returned `promoted` or found an existing Offer.

For fetch:
- New raw event + new Offer: count one created effect.
- Same job/event replay: count zero new business effects; mark the attempt as replayed.
- New job observing the same retailer item later: retain a distinct observation; count the actual update/create outcome according to the persistence result.
- Rejected/unmatched event: count the attempt outcome, but do not count a published offer.

For refresh, the persistence result must explicitly distinguish applied observation from replay/no-op. A successful no-op replay must not be reported as a new offer update.

Do not infer business totals by summing attempt counters. A later reporting view can select one terminal logical-job outcome or aggregate idempotent business-effect records.

## 5. Queue-specific requirements

- Celery retry uses the same task ID and increments `request.retries`; use that as the logical job/attempt pair.
- SQLite/PostgreSQL retries retain a queue job row and increment `attempts`; verify exact increment timing before wiring it into the handler.
- Stale recovery must increment or otherwise identify a new attempt before handler execution.
- Discovery child dispatch is a separate concern. A repeated discovery execution may enqueue new child fetch jobs. Do not claim this design solves that. A durable outbox / deterministic child identity needs its own design and must preserve later scheduled discoveries as fresh jobs.

## 6. Migration and compatibility

- All new columns nullable initially; existing run rows remain valid.
- No backfill of historical job IDs or attempt numbers: the information is not reliably recoverable.
- No change to IngestionRaw, MatchAudit, PriceHistory idempotency keys in this work.
- No automatic rewriting of historical counters.
- Manual/admin run creation remains supported with null job metadata.

## 7. Required tests before implementation is considered complete

1. Same job, attempts 1 and 2 create two distinct run rows.
2. Duplicate (job_id, attempt_number) cannot create a second attempt.
3. Legacy call without job metadata still works.
4. Celery retry forwards stable task ID and incremented attempt number.
5. SQLite and PostgreSQL queue workers forward the correct one-based attempt number, including stale recovery.
6. Replaying a promoted ingestion event creates a distinct attempt but zero new business-effect counters.
7. A new job for the same retailer product remains a distinct observation.
8. Failed attempt followed by successful retry preserves both attempt records and does not inflate business-effect totals.
9. Discovery retry child dispatch is tested separately; no false claim of outbox semantics.

## 8. Explicit non-goals

- No Neon or production database operations.
- No queue deployment, worker restart, cutover, merge, or release.
- No broad redesign of DiscoveryRun/ExtractionRun.
- No deduplication by price, timestamp, URL, GTIN, canonical variant, or retailer product alone.
- No conversion of attempt telemetry into business totals without a defined consumer and metric contract.

## 9. Implementation gate

Queue inspection is now complete: SQLite and PostgreSQL both increment `attempts` atomically during claim, return the incremented value, and stale recovery does not increment it; the increment occurs on the next claim. Celery uses the same task ID and exposes retry count through `self.request.retries`. The remaining implementation gate is to add handler propagation and schema support in a small PR, followed by isolated PostgreSQL and SQLite tests. Keep this PR Draft until the complete matrix above passes.
