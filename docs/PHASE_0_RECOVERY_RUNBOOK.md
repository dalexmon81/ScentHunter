# Phase 0 — PostgreSQL Recovery Runbook

Status: procedure drafted; full restore drill and approved RPO/RTO targets remain open.

## Scope

This runbook covers recovery of the PostgreSQL Catalog-First backend used by
the Fly app `scenthunter`. It does not authorize a production cutover, queue
replay, destructive repair, or a change to Fly secrets.

## Recovery sequence

1. **Declare and contain the incident.** Record the incident time and the last
   known healthy API/worker deployment. Prevent new ingestion writes by
   following the approved Fly incident procedure. Do not delete, reset, or
   bulk-requeue existing ingestion jobs.
2. **Select the recovery point.** Identify the latest known-good Neon backup
   branch and record its creation/restore timestamp. Do not use the unrelated
   Neon default `production` branch as a substitute for the operational
   `scenthunter_offerfirst` dataset.
3. **Create an isolated restore branch.** Clone the selected backup into a new
   branch. Keep the production branch untouched. Record source branch ID,
   restore branch ID, parent relation, and creation time.
4. **Verify database integrity.** Confirm the Alembic revision, expected
   application table set, key table row counts, and all documented foreign-key
   orphan checks. Compare counts against the selected backup point, not against
   a different dataset.
5. **Run the read-only application smoke.** Use only a dedicated SELECT-only
   credential for the disposable clone. Confirm the database name, read-only
   transaction mode, role privileges, `GET /api/catalog/status`, and one
   representative `GET /api/catalog/search`. Do not use the database owner,
   a superuser, or the production connection URL.
6. **Obtain explicit cutover approval.** Before changing Fly's database
   connection, confirm the restore point and application smoke evidence with
   the project owner. Production cutover and worker resumption are separate
   authorized actions; this runbook does not authorize them automatically.
7. **Cut over and validate.** After approval, update the production connection
   through the approved secret/deployment process, deploy the API, verify API
   health and catalog search, then resume workers. Confirm queue processing
   and offer freshness before declaring recovery complete.
8. **Record the result.** Record incident start, backup timestamp, restore
   branch creation, API smoke completion, cutover time, first successful
   catalog request, and worker resumption. Preserve the branch and logs until
   the incident review is complete.

## RPO / RTO

- **RPO target:** pending explicit owner approval. Measure the data-loss window
  as incident time minus the timestamp of the last verified recoverable backup.
- **RTO target:** pending explicit owner approval. Measure recovery time from
  incident declaration to successful production API/catalog validation and
  authorized worker resumption.
- **Measured RPO/RTO:** not yet available. The current clone/schema checks are
  not a completed application-level disaster-recovery exercise.

## Current evidence

The isolated restore clone `br-super-union-bazl2yhp` was verified at
`0007_catalog_identity`. It contains 20 application tables (21 public base
tables including `alembic_version`), and the latest rechecked orphan counts
for offers, price history and raw-store references were all zero. The
application-level read-only API smoke, independent logical backup/restore,
production cutover, and measured RPO/RTO remain open.
