# Notino API.SH provider — legacy, inactive

API.SH is an independent third-party data provider, not a Notino-owned API.
It is **not used** by the Catalog-First Notino worker or by the Notino
scraper's search entrypoint. It is not approved as a production source.

The current worker uses the direct Notino.fr public-storefront connector in
`backend/app/connectors/notino_public.py`. That connector makes bounded
requests to the retailer storefront, does not use login credentials or
proxies, and fails closed when the retailer blocks a request or the product
page lacks explicit evidence.

The old helper `_search_apish` and its smoke script remain only as isolated
legacy code pending a separate cleanup. The manual API.SH live-probe workflow
has been removed from the active PR branch. Do not configure or dispatch API.SH
for production ingestion.

Any future use of API.SH would require a separate provider review, written
commercial permission for the intended data use, explicit freshness semantics,
pagination/identity handling, and independent end-to-end tests. Provider
retrieval time must never be represented as a Notino source-update timestamp.

No API.SH live request, PostgreSQL write, worker activation, migration, or
production deployment is part of this PR change.
