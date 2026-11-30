"""Celery tasks for implemented catalog worker stages.

Parsing, normalization, canonical matching, validation and promotion currently
form one atomic persistence operation in fetch. They are not separate tasks
until each has durable inputs, outputs and retry/idempotency boundaries.
"""
from __future__ import annotations
from celery import Task
from app.connectors.base import ConnectorUnavailable
from app.workers.celery_app import celery_app

class HandlerNotConfigured(RuntimeError):
    pass

def _execute(
    stage: str, payload: dict, *, job_id: str | None = None,
    attempt_number: int | None = None,
):
    if not isinstance(payload, dict):
        raise TypeError("task payload must be a JSON object")
    from app.workers.runtime import get_handler
    handler = get_handler(stage)
    if handler is None:
        raise HandlerNotConfigured(f"worker handler is not configured: {stage}")
    if job_id is None:
        return handler(payload)
    return handler(
        payload, job_id=job_id,
        attempt_number=attempt_number if attempt_number is not None else 1,
    )

class RetryableCatalogTask(Task):
    autoretry_for = (TimeoutError, ConnectionError, ConnectorUnavailable)
    retry_backoff = True
    retry_backoff_max = 900
    retry_jitter = True
    max_retries = 5
    acks_late = True
    reject_on_worker_lost = True

@celery_app.task(bind=True, base=RetryableCatalogTask, name="app.workers.tasks.discover_store_products")
def discover_store_products(self, payload: dict):
    return _execute("discover", payload, job_id=self.request.id, attempt_number=self.request.retries + 1)

@celery_app.task(bind=True, base=RetryableCatalogTask, name="app.workers.tasks.fetch_store_offers")
def fetch_store_offers(self, payload: dict):
    return _execute("fetch", payload, job_id=self.request.id, attempt_number=self.request.retries + 1)

@celery_app.task(bind=True, base=RetryableCatalogTask, name="app.workers.tasks.refresh_price_and_stock")
def refresh_price_and_stock(self, payload: dict):
    return _execute("refresh", payload, job_id=self.request.id, attempt_number=self.request.retries + 1)

# Bootstrap registration is local-only: no DB engine, feed download or Redis
# connection is created until a task is actually executed.
from app.workers.notino_runtime import register_notino_handlers
from app.workers.legacy_runtime import register_catalog_handlers
register_notino_handlers()
register_catalog_handlers()
