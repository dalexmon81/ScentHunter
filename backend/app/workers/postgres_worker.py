"""Dedicated PostgreSQL queue worker for canonical catalog ingestion."""
from __future__ import annotations

import logging
import os
import threading
import signal
import socket
import time
import traceback
from datetime import datetime, timedelta, timezone
from uuid import UUID
from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.exc import SQLAlchemyError
from app.models import Offer, Store
from app.connectors.legacy_scrapers import STORE_SLUGS
from app.workers.queueing import enqueue_offer_refresh
from app.workers.postgres_queue import enqueue_daily_once

from app.db import make_session_factory
from app.workers import tasks as _registered_tasks  # noqa: F401
from app.workers.runtime import get_handler
from app.workers.postgres_queue import claim_next, fail_or_retry, finish, heartbeat, recover_stale

logging.basicConfig(level=os.environ.get("SCENTHUNTER_WORKER_LOG_LEVEL", "INFO"))
log = logging.getLogger("scenthunter.postgres_worker")
_STOP = False


def _stop(_signum, _frame):
    global _STOP
    _STOP = True


def _legacy_discovery_enabled(store_slug: str, env=None) -> bool:
    """Keep OriOudh legacy discovery opt-in; Shopify activation is separate."""
    env = os.environ if env is None else env
    if store_slug == "orioudh":
        return str(env.get("SCENTHUNTER_ORIOUDH_LEGACY_DISCOVERY_ENABLED", "0")).strip() == "1"
    return True


def _schedule_daily_discovery(session_factory) -> None:
    day = datetime.now(timezone.utc).date().isoformat()
    try:
        with session_factory() as session:
            store_id = session.scalar(select(Store.id).where(Store.slug == "notino-fr", Store.status == "active"))
        if store_id is not None:
            job_id = enqueue_daily_once("schedule:notino-fr:daily-discovery", "discover",
                {"store_id": str(store_id), "cursor": None, "limit": 100}, day)
            if job_id:
                log.info("Queued daily Notino discovery job=%s day=%s", job_id, day)
        with session_factory() as session:
            stores = session.execute(select(Store.id, Store.slug).where(
                Store.status == "active", Store.slug.in_(tuple(STORE_SLUGS))
            )).all()
        for store_id, slug in stores:
            if not _legacy_discovery_enabled(slug):
                log.info("Skipping legacy discovery store=%s; explicit opt-in is disabled", slug)
                continue
            connector_key = STORE_SLUGS[slug]
            if not os.environ.get("SCENTHUNTER_DISCOVERY_QUERIES_" + connector_key.upper(), "").strip():
                continue
            job_id = enqueue_daily_once("schedule:" + slug + ":daily-discovery", "discover",
                {"store_id": str(store_id), "cursor": None, "limit": 100}, day)
            if job_id:
                log.info("Queued daily legacy discovery store=%s job=%s", slug, job_id)
    except Exception:
        log.exception("Unable to schedule daily PostgreSQL discovery")


def _refresh_external_id(store_slug: str, external_product_id: str | None, product_url: str | None) -> str:
    """Choose the stable fetch key; Bplatz requires its product URL, not its GTIN."""
    value = product_url if store_slug == "bplatz" else external_product_id
    return str(value or "").strip()


def _schedule_active_offer_refresh(session_factory) -> None:
    enabled = os.environ.get("SCENTHUNTER_ACTIVE_OFFER_REFRESH_ENABLED", "1").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return
    try:
        with session_factory() as session:
            # Only offers approaching the 24h publishability expiry need a
            # refresh job. Enqueueing every active offer every 30 minutes
            # flooded the queue (60+ queued refreshes on 2026-12-11) and
            # already-expired backlog starved offers expiring soon, e.g.
            # Azzaro EDT Intense 100 ml at Parfumzentrum expired unrefreshed.
            # Offers captured 12-24h ago go first (oldest first); already
            # expired offers follow, also oldest first.
            now = datetime.now(timezone.utc)
            rows = session.execute(select(
                Store.slug, Offer.store_id, Offer.external_product_id, Offer.url
            ).join(Store).where(
                Store.status == "active", Store.slug.in_(("notino-fr", *tuple(STORE_SLUGS))),
                Offer.status == "active",
                Offer.external_product_id.is_not(None),
                Offer.captured_at < now - timedelta(hours=12),
            ).order_by(
                case((Offer.captured_at >= now - timedelta(hours=24), 0), else_=1),
                Offer.captured_at.asc(),
            ).limit(50)).all()  # Fase 0 cap: retailer rate + 1GB machine
        for store_slug, store_id, external_product_id, product_url in rows:
            # Bplatz legacy rows use GTIN as external_product_id; its parser fetches
            # by product URL. Keep canonical identity unchanged and refresh by URL.
            refresh_id = _refresh_external_id(store_slug, external_product_id, product_url)
            if refresh_id:
                enqueue_offer_refresh(store_id, refresh_id)
    except Exception:
        log.exception("Unable to schedule PostgreSQL active-offer refresh")


def _heartbeat_job(job_id: str, worker_id: str, stop_event: threading.Event) -> None:
    """Keep the PostgreSQL lease alive while a synchronous connector runs."""
    while not stop_event.wait(60):
        try:
            if not heartbeat(job_id, worker_id):
                log.warning("Lost PostgreSQL job lease job=%s worker=%s", job_id, worker_id)
                return
        except Exception:
            # A transient database outage should not kill the handler thread;
            # stale recovery remains the fallback if heartbeats cannot resume.
            log.exception("Unable to extend PostgreSQL job lease job=%s", job_id)


def _stop_heartbeat(stop_event, heartbeat_thread) -> None:
    if stop_event is not None:
        stop_event.set()
    if heartbeat_thread is not None:
        heartbeat_thread.join(timeout=5)


def _automation_loop(session_factory) -> None:
    """Fase 0: scheduled discovery/fill-holes rotation + daily diagnosis."""
    from app.workers.automation import (
        automation_enabled, env_int, run_automation_cycle, run_daily_diagnosis,
    )
    if not automation_enabled():
        log.info("Automation disabled by SCENTHUNTER_AUTOMATION_ENABLED")
        return
    cycle_seconds = env_int("SCENTHUNTER_AUTOMATION_CYCLE_MINUTES", 30) * 60
    while not _STOP:
        try:
            run_daily_diagnosis(session_factory)
            run_automation_cycle(session_factory)
        except Exception:
            log.exception("Automation cycle failed; next cycle will retry")
        for _ in range(cycle_seconds):
            if _STOP:
                return
            time.sleep(1)


def main() -> None:
    global _STOP
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    session_factory = make_session_factory()
    log.info("PostgreSQL ingestion worker started worker=%s", worker_id)
    threading.Thread(
        target=_automation_loop, args=(session_factory,),
        name="fase0-automation", daemon=True,
    ).start()
    last_recovery = 0.0
    last_schedule = 0.0
    last_refresh_schedule = 0.0
    db_failure_streak = 0
    while not _STOP:
        now = time.monotonic()
        if now - last_recovery >= 30:
            try:
                recovered = recover_stale()
                if recovered:
                    log.warning("Recovered stale PostgreSQL ingestion jobs count=%s", recovered)
            except Exception:
                log.exception("PostgreSQL queue stale-job recovery failed")
            last_recovery = now
        if now - last_schedule >= 60:
            _schedule_daily_discovery(session_factory)
            last_schedule = now
        if now - last_refresh_schedule >= 1800:
            _schedule_active_offer_refresh(session_factory)
            last_refresh_schedule = now
        job = None
        heartbeat_stop = None
        heartbeat_thread = None
        try:
            job = claim_next(worker_id)
            db_failure_streak = 0
            if job is None:
                time.sleep(2)
                continue
            handler = get_handler(job["stage"])
            if handler is None:
                raise RuntimeError(f"no registered handler for stage={job['stage']}")
            log.info("Claimed PostgreSQL job=%s stage=%s attempt=%s",
                     job["id"], job["stage"], job["attempts"])
            heartbeat_stop = threading.Event()
            heartbeat_thread = threading.Thread(
                target=_heartbeat_job,
                args=(str(job["id"]), worker_id, heartbeat_stop),
                name=f"queue-heartbeat-{job['id']}",
                daemon=True,
            )
            heartbeat_thread.start()
            try:
                result = handler(job["payload"])
            finally:
                _stop_heartbeat(heartbeat_stop, heartbeat_thread)
            finish(str(job["id"]))
            log.info("Completed PostgreSQL job=%s stage=%s result=%s",
                     job["id"], job["stage"], result)
        except Exception as exc:
            _stop_heartbeat(heartbeat_stop, heartbeat_thread)
            if job is None and isinstance(exc, SQLAlchemyError):
                db_failure_streak += 1
                retry_delay = min(300, 30 * (2 ** min(db_failure_streak - 1, 4)))
                log.error(
                    "PostgreSQL unavailable; pausing worker retries for %s seconds (failure_streak=%s, error=%s)",
                    retry_delay, db_failure_streak, type(exc).__name__,
                )
                time.sleep(retry_delay)
                continue
            if job is not None:
                retry_after_seconds = getattr(exc, "retry_after_seconds", None)
                cooldown_store_id = None
                if retry_after_seconds is not None:
                    try:
                        candidate_store_id = UUID(str(job.get("payload", {}).get("store_id")))
                        with session_factory() as session:
                            store_slug = session.scalar(select(Store.slug).where(Store.id == candidate_store_id))
                        if store_slug in {"bplatz", "parfumcity-nl", "perfumemarket"}:
                            cooldown_store_id = str(candidate_store_id)
                        else:
                            retry_after_seconds = None
                    except (TypeError, ValueError):
                        retry_after_seconds = None
                status = fail_or_retry(
                    str(job["id"]), int(job["attempts"]),
                    f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}",
                    retryable=not isinstance(exc, (ValueError, TypeError, LookupError)),
                    retry_after_seconds=retry_after_seconds,
                    cooldown_store_id=cooldown_store_id,
                )
                log.exception("PostgreSQL job=%s stage=%s status=%s",
                              job["id"], job["stage"], status)
            else:
                log.exception("PostgreSQL worker loop error")
                time.sleep(5)
    session_factory.kw["bind"].dispose()
    log.info("PostgreSQL ingestion worker stopped worker=%s", worker_id)


if __name__ == "__main__":
    main()
