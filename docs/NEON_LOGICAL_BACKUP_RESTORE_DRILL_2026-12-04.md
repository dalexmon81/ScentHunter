# Neon logical backup and restore drill — 2026-12-04

## Result

**PASS** — workflow run [47303519024](https://github.com/dalexmon81/ScentHunter/actions/runs/47303519024)

The drill exported the approved disposable Neon clone with `pg_dump`, restored it into a clean PostgreSQL 18 service database, and compared the restored database with the source.

## Source safety checks

- Database: `scenthunter_offerfirst`
- Neon branch ID: `br-orange-unit-ba8jyfps`
- Source role: `scenthunter_restore_reader`
- `transaction_read_only`: `on`
- Elevated role/database privileges: all false
- `pg_read_all_data` membership: true
- Source connection URL and password are never printed.
- No production database, application worker, migration, seed, or deploy is part of this drill.

The workflow validates both the database name and exact Neon branch ID before starting `pg_dump`. The Python comparison repeats the identity and read-only checks.

## Backup and restore evidence

| Check | Result |
|---|---|
| Source preflight | PASS |
| Logical dump (`pg_dump --format=custom`) | PASS |
| Dump table-of-contents validation (`pg_restore --list`) | PASS |
| Dump size | 99,293,109 bytes (about 94.7 MiB) |
| Restore into clean PostgreSQL 18 database | PASS |
| Alembic revision comparison | PASS — `0007_catalog_identity` |
| Table inventory and every table row count | PASS — 21 tables |
| Column metadata comparison | PASS |
| Installed extension comparison | PASS |
| Final result | `LOGICAL_BACKUP_RESTORE_RESULT=PASS` |

## Restored table row counts

The source and restored database had identical counts:

| Table | Rows |
|---|---:|
| `alembic_version` | 1 |
| `brand_aliases` | 0 |
| `brands` | 65 |
| `discovery_runs` | 0 |
| `extraction_runs` | 0 |
| `fragrance_aliases` | 0 |
| `fragrances` | 1,403 |
| `ingestion_queue_jobs` | 230,448 |
| `ingestion_queue_schedule` | 13 |
| `ingestion_raw` | 102,321 |
| `ingestion_runs` | 105,821 |
| `legacy_product_id_map` | 1,417 |
| `legacy_variant_id_map` | 547 |
| `match_audit` | 684 |
| `offers` | 183 |
| `price_history` | 15,214 |
| `product_variant_aliases` | 0 |
| `product_variant_gtins` | 12 |
| `product_variants` | 556 |
| `store_products` | 33,250 |
| `stores` | 13 |

## Failure analysis and corrections

The earlier failed runs exposed three separate issues:

1. The workflow referenced `job.services.restore-postgres.id` in job-level environment variables. That context is only available at step scope; GitHub rejected the workflow before creating a job. The reference was moved to the individual steps.
2. The GitHub secret contained trailing newline characters, which libpq interpreted as part of the `sslmode` value. The workflow and validation script now trim surrounding whitespace without logging the URL.
3. The validation script pinned an obsolete Neon hostname. It now pins the approved branch ID and database, and performs a read-only preflight before the dump.

## Scope and retention limitation

This was a **successful disposable restore drill**, not a retained disaster-recovery backup. The 99,293,109-byte dump existed inside the temporary GitHub Actions PostgreSQL service container. That container was removed at job cleanup; the dump was not uploaded as an artifact or copied to durable backup storage.

Therefore, this result proves that the logical export can be restored and validated. It does not yet prove scheduled backup retention, off-site storage, encryption/key management, alerting, or a production recovery-time objective.

## Reproduction

The workflow is `.github/workflows/neon-logical-backup-restore.yml`. It runs on a change to that workflow on `main`, or through manual dispatch. It requires the dedicated read-only `RESTORE_DRILL_DATABASE_URL` secret and refuses to proceed unless the source is the expected database and Neon branch.

Validation code: `backend/scripts/logical_backup_restore_smoke.py`.
