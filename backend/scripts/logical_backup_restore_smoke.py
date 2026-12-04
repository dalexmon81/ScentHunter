"""Validate a full logical pg_dump/pg_restore against a disposable Neon clone.

The source connection is read-only. The target is a fresh local PostgreSQL
service in GitHub Actions. No production endpoint, worker, or app startup is
used.
"""
from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

EXPECTED_DATABASE = os.environ.get("RESTORE_EXPECTED_DATABASE", "scenthunter_offerfirst")
EXPECTED_NEON_BRANCH_ID = os.environ.get("RESTORE_EXPECTED_BRANCH_ID", "br-orange-unit-ba8jyfps")


def table_counts(conn: psycopg.Connection) -> dict[tuple[str, str], int]:
    tables = conn.execute(
        """
        SELECT n.nspname, c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p')
          AND n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname NOT LIKE 'pg_toast%'
        ORDER BY n.nspname, c.relname
        """
    ).fetchall()
    counts: dict[tuple[str, str], int] = {}
    for schema_name, table_name in tables:
        query = sql.SQL("SELECT count(*) FROM {}.{}").format(
            sql.Identifier(schema_name), sql.Identifier(table_name)
        )
        counts[(schema_name, table_name)] = conn.execute(query).fetchone()[0]
    return counts


def columns(conn: psycopg.Connection) -> list[tuple]:
    return conn.execute(
        """
        SELECT table_schema, table_name, ordinal_position, column_name,
               data_type, udt_schema, udt_name, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
          AND table_schema NOT LIKE 'pg_toast%'
        ORDER BY table_schema, table_name, ordinal_position
        """
    ).fetchall()


def extensions(conn: psycopg.Connection) -> list[tuple[str, str]]:
    return conn.execute(
        "SELECT extname, extversion FROM pg_extension ORDER BY extname"
    ).fetchall()


def main() -> int:
    # Normalize copy/pasted GitHub secrets that may include trailing newlines.
    source_url = os.environ["RESTORE_EXPORT_DATABASE_URL"].strip()
    target_url = os.environ["RESTORE_TARGET_DATABASE_URL"]
    parsed = urlsplit(source_url)
    if parsed.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("Source must be a PostgreSQL URL")
    if (parsed.path or "").lstrip("/") != EXPECTED_DATABASE:
        raise RuntimeError("Source URL does not point to the expected disposable database")
    with psycopg.connect(source_url, options="-c default_transaction_read_only=on") as source:
        actual_branch_id = source.execute(
            "SELECT current_setting('neon.branch_id', true)"
        ).fetchone()[0]
        print("SOURCE_NEON_BRANCH_ID", actual_branch_id)
        if actual_branch_id != EXPECTED_NEON_BRANCH_ID:
            raise RuntimeError("Source URL is not the approved disposable Neon clone branch")

        identity = source.execute(
            """
            SELECT current_database(), current_user,
                   r.rolsuper, r.rolcreatedb, r.rolcreaterole,
                   r.rolreplication, r.rolbypassrls,
                   has_database_privilege(current_user, current_database(), 'CREATE'),
                   pg_has_role(current_user, 'pg_read_all_data', 'member')
            FROM pg_roles r WHERE r.rolname = current_user
            """
        ).fetchone()
        print("SOURCE_IDENTITY", identity)
        if identity[0] != EXPECTED_DATABASE:
            raise RuntimeError("Connected source database does not match expected database")
        if identity[1] == "neondb_owner" or any(identity[2:8]):
            raise RuntimeError("Source role is privileged; refusing logical backup")
        if identity[8] is not True:
            raise RuntimeError("Source role must be a member of pg_read_all_data on the disposable clone")
        if source.execute("SHOW transaction_read_only").fetchone()[0] != "on":
            raise RuntimeError("Source connection is not read-only")
        source_counts = table_counts(source)
        source_columns = columns(source)
        source_extensions = extensions(source)
        source_revision = source.execute(
            "SELECT version_num FROM alembic_version ORDER BY version_num DESC LIMIT 1"
        ).fetchone()[0]

    with psycopg.connect(target_url) as target:
        target.execute("SET default_transaction_read_only = on")
        target_counts = table_counts(target)
        target_columns = columns(target)
        target_extensions = extensions(target)
        target_revision = target.execute(
            "SELECT version_num FROM alembic_version ORDER BY version_num DESC LIMIT 1"
        ).fetchone()[0]

    print("SOURCE_ALEMBIC_REVISION", source_revision)
    print("TARGET_ALEMBIC_REVISION", target_revision)
    if source_revision != target_revision:
        raise RuntimeError("Alembic revision differs after logical restore")
    if source_counts != target_counts:
        missing = sorted(set(source_counts) - set(target_counts))
        extra = sorted(set(target_counts) - set(source_counts))
        changed = {
            f"{schema}.{table}": (source_counts[(schema, table)], target_counts.get((schema, table)))
            for schema, table in source_counts
            if source_counts[(schema, table)] != target_counts.get((schema, table))
        }
        print("TABLE_COUNT_DIFF", {"missing": missing, "extra": extra, "changed": changed})
        raise RuntimeError("Table inventory or row counts differ after logical restore")
    if source_columns != target_columns:
        raise RuntimeError("Column metadata differs after logical restore")
    if source_extensions != target_extensions:
        raise RuntimeError("Installed extensions differ after logical restore")

    print("RESTORED_TABLES", len(source_counts))
    print("RESTORED_ROW_COUNTS", {f"{s}.{t}": n for (s, t), n in source_counts.items()})
    print("LOGICAL_BACKUP_RESTORE_RESULT=PASS")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"LOGICAL_BACKUP_RESTORE_RESULT=FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
