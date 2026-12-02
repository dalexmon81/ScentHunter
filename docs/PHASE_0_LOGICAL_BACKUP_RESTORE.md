# Phase 0 — independent logical backup and restore drill

This drill is deliberately separate from Neon branch cloning. It exports the
approved disposable restore clone with PostgreSQL `pg_dump`, restores the
custom-format dump into a fresh PostgreSQL 18 service in GitHub Actions, and
compares the restored database with the source.

## Safety boundaries

- Source endpoint is pinned in the validation script to the dedicated
  `phase0-restore-test-2026-12-02` Neon compute endpoint.
- Source database must be `scenthunter_offerfirst`.
- Source role must not be `neondb_owner`, superuser, database creator,
  role creator, replication role, or RLS bypass role.
- Source session is forced read-only; the script independently checks
  `transaction_read_only=on`.
- The workflow only reads the disposable Neon clone. It never connects to the
  operational branch, starts workers, runs migrations, or deploys the app.
- The restore target is a temporary PostgreSQL 18 service inside the Actions
  job. The dump is not uploaded as an artifact and is discarded when the job
  ends.

## One-time permission on the disposable clone

The existing `scenthunter_restore_reader` role currently has SELECT access
only to the seven catalog API tables. A complete `pg_dump` needs read access
to every table and sequence in the clone. In Neon SQL Editor, first select
branch `phase0-restore-test-2026-12-02` and database
`scenthunter_offerfirst`, then run this single statement as the database
owner:

```sql
GRANT pg_read_all_data TO scenthunter_restore_reader;
```

This predefined PostgreSQL role grants read access to all tables, views and
sequences; it does not grant write, schema-creation, role-management or
superuser privileges. Apply it **only** to the disposable restore-test branch,
never to the operational or production branch. The existing role's
`default_transaction_read_only=on` setting remains in place.

The workflow reuses the existing repository Actions secret
`RESTORE_DRILL_DATABASE_URL`. It must contain the connection URL for
`scenthunter_restore_reader` on the approved restore-test endpoint, not the
owner URL.

## Run

1. Apply the one-time grant above on the disposable clone only.
2. Confirm the repository secret `RESTORE_DRILL_DATABASE_URL` still points
   to that clone and uses `scenthunter_restore_reader`.
3. Open Actions → **ScentHunter - isolated logical backup and restore drill**
   → Run workflow on branch `phase0-logical-backup-restore-drill`.
4. Keep the database input as `scenthunter_offerfirst`.

## Pass criteria

The workflow must complete all of these steps:

- `pg_dump --format=custom --no-owner --no-acl` completes successfully.
- `pg_restore --exit-on-error` restores the dump into a newly created,
  empty PostgreSQL 18 database.
- Alembic revision matches source and target.
- Every ordinary/partitioned table exists on both sides with identical row
  counts.
- Column metadata and installed extension inventories match.
- The final log contains `LOGICAL_BACKUP_RESTORE_RESULT=PASS`.

A failed run is not a passing restore drill. Preserve the job logs, fix the
specific issue, and rerun only against the disposable clone.

## Current recovery-policy proposal

Proposed targets pending operational approval:

- RPO: 24 hours.
- RTO: 4 hours.
- Retention: 30 days.

These are targets, not measured guarantees. The restore workflow measures the
logical export/restore path but does not itself create an off-site retained
backup. A separate scheduled export destination with access controls,
encryption, retention and periodic restore verification is still required
before Phase 0 can be declared fully closed.
