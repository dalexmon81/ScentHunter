# Logical backup and restore drill — 2026-12-04

## Result

**PASS.** GitHub Actions run [47304959551](https://github.com/dalexmon81/ScentHunter/actions/runs/47304959551) completed successfully on 2026-12-04.

The drill exported the disposable Neon clone, restored the logical dump into a clean PostgreSQL 18 database, and passed the automated source/target comparison. The workflow completed its cleanup step successfully.

## Source safety and identity

The source was the disposable Neon branch, not production:

- Project: `square-math-01119225`
- Branch: `phase0-restore-test-2026-12-03`
- Branch ID: `br-orange-unit-ba8jyfps`
- Database: `scenthunter_offerfirst`
- Source role: `scenthunter_restore_reader`
- Source transaction mode: read-only (`on`)
- PostgreSQL major version used for the restore target: 18

The pre-export checks verified the expected database and branch identity, read-only transaction mode, and the restricted source role before allowing the export.

## Backup and restore evidence

- Logical dump: `LOGICAL_DUMP_CREATED=PASS`
- Dump size: **99,293,109 bytes** (about 99.3 MB)
- Clean target restore: `LOGICAL_RESTORE_COMPLETED=PASS`
- Comparison: `LOGICAL_BACKUP_RESTORE_RESULT=PASS`
- Restored tables compared: **21**
- Source Alembic revision: `0007_catalog_identity`
- Target Alembic revision: `0007_catalog_identity`

The comparison script checked the restored schema and row counts for every table. The run reported the following restored row counts:

| Table | Rows |
|---|---:|
| alembic_version | 1 |
| brand_aliases | 0 |
| brands | 65 |
| discovery_runs | 0 |
| extraction_runs | 0 |
| fragrance_aliases | 0 |
| fragrances | 1,403 |
| ingestion_queue_jobs | 230,448 |
| ingestion_queue_schedule | 13 |
| ingestion_raw | 102,321 |
| ingestion_runs | 105,821 |
| legacy_product_id_map | 1,417 |
| legacy_variant_id_map | 547 |
| match_audit | 684 |
| offers | 183 |
| price_history | 15,214 |
| product_variant_aliases | 0 |
| product_variant_gtins | 12 |
| product_variants | 556 |
| store_products | 33,250 |
| stores | 13 |

## Scope and limitations

This certifies the logical backup and restore drill for the specified disposable Neon clone at the time of the run. It does **not** certify a production backup, a production restore, point-in-time recovery, or the freshness/availability of retailer offers.

No production database was used as the backup source or restore target in this drill.
