# Monitoring

**Responsibility:** track connector health, consecutive failures, quarantine state and recovery evidence; expose operational signals for ingestion and offer freshness.

**Implementation ownership**
- `app.monitoring.connector_health`: single implementation for connector success/failure streaks and quarantine transitions.
- `app.models`: persisted Store and IngestionRun state.
- `app.workers`: calls monitoring actions at the boundaries of discovery, fetch and refresh jobs.
- API status routes expose read models; they do not implement health transitions.
- `scripts/ingestion_coverage_report.py`: read-only per-store quality report with run success/failure rates, ingestion throughput counts, promoted-row ratio, last-sync age and active-offer freshness split.

**Boundaries**
- No retailer HTTP requests, scraping or job scheduling.
- A successful health signal is not proof that a connector returned valid products or publishable offers.
- A fresh ingestion run does not guarantee a fresh published offer; the public offer gate remains authoritative.
- The coverage report counts offers captured in the last 24 hours but does not alter offer status or publication eligibility.
- Reported throughput is database event volume per hour, not HTTP request rate or latency.
- Error messages are reduced to counts in the coverage report; raw payloads and error text must not be added to logs or public responses.
- `app.services.connector_health` is a temporary compatibility re-export only.

**Operator procedure:** `docs/ops/phase10-observability-runbook.md`.

**Tests:** `backend/tests/test_connector_health.py` and `backend/tests/test_ingestion_coverage_report.py`.
