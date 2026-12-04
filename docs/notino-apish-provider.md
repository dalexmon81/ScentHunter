# Notino API.SH provider — Catalog-First

API.SH is an independent third-party provider for public Notino shop data. It is not an official Notino API and this integration does not imply commercial authorization from Notino.

## Runtime selection

The Catalog-First Notino worker supports an opt-in provider selector:

- `SCENTHUNTER_NOTINO_PROVIDER=api_sh` selects API.SH.
- `APISH_API_KEY` is read only from the runtime environment; never commit it.
- `SCENTHUNTER_NOTINO_APISH_QUERY_FR` is optional; the default discovery query is `parfum`.
- If the selector is absent, the existing direct Notino connector remains selected.
- This change does not set secrets, activate workers, or deploy anything.

## Freshness and publication

Every API.SH request uses `fresh=1` to bypass the provider's documented 24-hour cache. The connector records API.SH's `fetched_at` and `cached` metadata. An offer can pass the Notino freshness gate only when the response is explicitly uncached and the provider's source-fetch timestamp is timezone-aware, not in the future, and no older than 15 minutes.

This timestamp is stored as a provider observation time. It is not described as a Notino retailer-update timestamp. Missing, cached, malformed, or stale timestamps fail closed.

Offers still pass through StoreProduct persistence, canonical variant matching, explicit currency/price/availability checks and the shared Offer publication gate. User-facing searches remain catalog-only.

## Cost guard

API.SH documents 1,000 free credits per month and one credit per Notino search or product request. The integration does not buy credits or configure automatic top-ups. Before adding the key to a runtime, set the API.SH key's monthly credit cap to 1,000 and a daily spend limit in the provider dashboard. This repository change makes no provider account or billing changes.

## Current activation status

The connector and tests are added behind an opt-in runtime setting. A bounded CI live probe has verified API.SH authentication, one Notino FR search and one Notino FR product-detail request using the GitHub Actions secret (two provider credits total per run). The CI suite has passed 66 tests and 14 subtests, including worker pagination, an in-memory SQLite end-to-end ingestion test that creates StoreProduct/Offer/PriceHistory only in the disposable test database, and offer refresh/publication freshness checks. The live provider probe is now explicitly opt-in by commit marker so ordinary branch pushes do not consume API credits. No production secret has been changed, no production worker/deploy/database operation has been run, and the provider selector remains opt-in. Activation still requires separate production configuration approval.
