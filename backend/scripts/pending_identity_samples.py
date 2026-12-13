"""Read-only samples of unresolved retailer identity facts for matching analysis."""
from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.orm import Session

from scripts.coverage_discovery_batch import _pending_rows
from scripts.diagnose_offer_freshness import _read_only_engine, _verify_session_read_only
from scripts.pending_diagnosis import diagnose


def main() -> int:
    engine = _read_only_engine()
    try:
        with engine.connect() as connection:
            _verify_session_read_only(connection)
            try:
                transaction_read_only = connection.exec_driver_sql(
                    "SHOW transaction_read_only"
                ).scalar()
                if str(transaction_read_only).lower() not in {"on", "true", "1"}:
                    raise RuntimeError("PostgreSQL transaction is not read-only.")
                with Session(bind=connection) as session:
                    rows = _pending_rows(session, limit=1000)
                    reports = {}
                    for store in ("easycosmetic-de", "parfumzentrum-de", "sabina-es"):
                        selected = [row for row in rows if row.get("store") == store]
                        reports[store] = diagnose(selected, examples_per_reason=8)
                print(json.dumps({
                    "read_only": True,
                    "sample_limit_total": 1000,
                    "stores": reports,
                }, ensure_ascii=False, default=str, indent=2))
            finally:
                try:
                    connection.rollback()
                except Exception:
                    pass
                try:
                    connection.exec_driver_sql("SET default_transaction_read_only = off")
                except Exception as exc:
                    print(f"WARNING: could not reset read-only flag: {exc}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
