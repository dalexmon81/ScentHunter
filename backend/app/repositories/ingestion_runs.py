"""Durable lifecycle helpers for catalog connector ingestion runs.

The caller owns the SQLAlchemy transaction. These helpers never commit, enqueue
work, or perform network I/O, so workers can persist progress incrementally.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Final
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import CeleryJobAttempt, DiscoveryRun, ExtractionRun, IngestionRun, Store, StoreProduct


def _allocate_celery_attempt(session: Session, job_id: str) -> int:
    """Atomically allocate a fresh attempt for every actual Celery handler start."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError(f"unsupported attempt allocator database: {dialect}")

    statement = insert(CeleryJobAttempt).values(job_id=job_id, last_attempt=1)
    statement = statement.on_conflict_do_update(
        index_elements=[CeleryJobAttempt.job_id],
        set_={"last_attempt": CeleryJobAttempt.last_attempt + 1},
    ).returning(CeleryJobAttempt.last_attempt)
    attempt = session.scalar(statement)
    if attempt is None:
        raise RuntimeError("could not allocate Celery execution attempt")
    return int(attempt)

_COUNTERS: Final = (
    "products_discovered",
    "offers_created",
    "offers_updated",
    "offers_rejected",
)
_TERMINAL_STATUSES: Final = {"completed", "partial", "failed"}


def start_ingestion_run(
    session: Session, *, store_id: UUID, job_id: str | None = None,
    attempt_number: int | None = None, allocate_attempt: bool = False,
) -> UUID:
    """Create one execution-attempt record for an existing canonical store.

    Database-queue callers provide their claim-time attempt number. Celery
    callers request an atomic database allocation for every handler start,
    including broker redeliveries where Celery's retries counter is unchanged.
    Manual/legacy callers may omit all queue metadata.
    """
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")
    if job_id is None and (attempt_number is not None or allocate_attempt):
        raise ValueError("attempt metadata requires job_id")
    if job_id is not None:
        job_id = str(job_id).strip()
        if not job_id or len(job_id) > 255:
            raise ValueError("job_id must contain 1 to 255 characters")
        if allocate_attempt:
            if attempt_number is not None:
                raise ValueError("allocated attempts must not provide attempt_number")
            attempt_number = _allocate_celery_attempt(session, job_id)
        elif isinstance(attempt_number, bool) or not isinstance(attempt_number, int) or attempt_number < 1:
            raise ValueError("attempt_number must be a positive integer")
    row = IngestionRun(
        store_id=store_id, job_id=job_id, attempt_number=attempt_number,
        status="running", errors=[],
    )
    session.add(row)
    session.flush()
    return row.id


def record_ingestion_progress(
    session: Session,
    *,
    run_id: UUID,
    products_discovered: int = 0,
    offers_created: int = 0,
    offers_updated: int = 0,
    offers_rejected: int = 0,
    error: str | None = None,
) -> None:
    """Atomically add non-negative counters and optionally retain one error."""
    increments = {
        "products_discovered": products_discovered,
        "offers_created": offers_created,
        "offers_updated": offers_updated,
        "offers_rejected": offers_rejected,
    }
    for name, value in increments.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} increment must be a non-negative integer")

    row = session.get(IngestionRun, run_id)
    if row is None:
        raise ValueError("unknown ingestion run")
    if row.status != "running":
        raise ValueError(f"cannot update ingestion run in status {row.status}")

    for name, value in increments.items():
        setattr(row, name, (getattr(row, name) or 0) + value)
    if error:
        errors = list(row.errors or [])
        errors.append(str(error)[:2000])
        row.errors = errors[-100:]
    session.flush()


def finish_ingestion_run(
    session: Session, *, run_id: UUID, status: str = "completed"
) -> None:
    """Close a running ingestion run exactly once."""
    if status not in _TERMINAL_STATUSES:
        raise ValueError(f"invalid terminal ingestion status: {status}")
    row = session.get(IngestionRun, run_id)
    if row is None:
        raise ValueError("unknown ingestion run")
    if row.status != "running":
        raise ValueError(f"cannot finish ingestion run in status {row.status}")
    row.status = status
    row.finished_at = datetime.now(timezone.utc)
    session.flush()



_DISCOVERY_TERMINAL_STATUSES: Final = {"completed", "partial", "failed"}
_EXTRACTION_TERMINAL_STATUSES: Final = {"completed", "partial", "failed", "rejected"}


def _validate_parent_run(session: Session, *, ingestion_run_id: UUID | None, store_id: UUID) -> None:
    if ingestion_run_id is None:
        return
    parent = session.get(IngestionRun, ingestion_run_id)
    if parent is None or parent.store_id != store_id:
        raise ValueError("ingestion_run_id does not belong to store")


def start_discovery_run(
    session: Session, *, store_id: UUID, discovery_method: str,
    ingestion_run_id: UUID | None = None, query_text: str | None = None,
    source_url: str | None = None,
) -> UUID:
    """Start one auditable retailer discovery page within an ingestion run."""
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")
    _validate_parent_run(session, ingestion_run_id=ingestion_run_id, store_id=store_id)
    method = str(discovery_method or "").strip()
    if not method:
        raise ValueError("discovery_method is required")
    if source_url is not None:
        parsed = urlparse(source_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_url must be an absolute HTTP(S) URL")
    row = DiscoveryRun(
        store_id=store_id, ingestion_run_id=ingestion_run_id,
        discovery_method=method[:40], query_text=query_text,
        source_url=source_url, status="running", errors=[],
    )
    session.add(row)
    session.flush()
    return row.id


def finish_discovery_run(
    session: Session, *, run_id: UUID, status: str = "completed",
    pages_scanned: int = 1, products_seen: int = 0,
    products_new: int = 0, products_existing: int = 0,
    error: str | None = None,
) -> None:
    """Persist one discovery page outcome and close it exactly once."""
    if status not in _DISCOVERY_TERMINAL_STATUSES:
        raise ValueError(f"invalid discovery terminal status: {status}")
    counters = {
        "pages_scanned": pages_scanned, "products_seen": products_seen,
        "products_new": products_new, "products_existing": products_existing,
    }
    for name, value in counters.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    row = session.get(DiscoveryRun, run_id)
    if row is None:
        raise ValueError("unknown discovery run")
    if row.status != "running":
        raise ValueError(f"cannot finish discovery run in status {row.status}")
    for name, value in counters.items():
        setattr(row, name, value)
    if error:
        row.errors = [str(error)[:2000]]
    row.status = status
    row.finished_at = datetime.now(timezone.utc)
    session.flush()


def start_extraction_run(
    session: Session, *, store_id: UUID, requested_url: str,
    ingestion_run_id: UUID | None = None,
    store_product_id: UUID | None = None,
    parser_version: str | None = None,
) -> UUID:
    """Start an auditable extraction only for a real, known retailer URL."""
    if session.get(Store, store_id) is None:
        raise ValueError("unknown store_id")
    _validate_parent_run(session, ingestion_run_id=ingestion_run_id, store_id=store_id)
    parsed = urlparse(str(requested_url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("requested_url must be an absolute HTTP(S) URL")
    if store_product_id is not None:
        product = session.get(StoreProduct, store_product_id)
        if product is None or product.store_id != store_id:
            raise ValueError("store_product_id does not belong to store")
    row = ExtractionRun(
        store_id=store_id, requested_url=requested_url.strip(),
        ingestion_run_id=ingestion_run_id, store_product_id=store_product_id,
        parser_version=(str(parser_version)[:80] if parser_version else None),
        status="running",
    )
    session.add(row)
    session.flush()
    return row.id


def finish_extraction_run(
    session: Session, *, run_id: UUID, status: str = "completed",
    http_status: int | None = None, response_sha256: str | None = None,
    extracted_fields: dict | None = None, error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    """Persist bounded extraction metadata, never the full retailer response."""
    if status not in _EXTRACTION_TERMINAL_STATUSES:
        raise ValueError(f"invalid extraction terminal status: {status}")
    if http_status is not None and (
        isinstance(http_status, bool) or not isinstance(http_status, int)
        or not 100 <= http_status <= 599
    ):
        raise ValueError("http_status must be between 100 and 599")
    if response_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", response_sha256):
        raise ValueError("response_sha256 must be a lowercase SHA-256 hex digest")
    if extracted_fields is not None and not isinstance(extracted_fields, dict):
        raise TypeError("extracted_fields must be a dict")
    row = session.get(ExtractionRun, run_id)
    if row is None:
        raise ValueError("unknown extraction run")
    if row.status != "running":
        raise ValueError(f"cannot finish extraction run in status {row.status}")
    row.status = status
    row.finished_at = datetime.now(timezone.utc)
    row.http_status = http_status
    row.response_sha256 = response_sha256
    row.extracted_fields = extracted_fields
    row.error_code = str(error_code)[:100] if error_code else None
    row.error_detail = str(error_detail)[:2000] if error_detail else None
    session.flush()
