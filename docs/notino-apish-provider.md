# Notino API.SH provider (inactive)

The API.SH adapter is retained as an isolated experiment only. It is not called by the production Notino search or Catalog-First ingestion path. Production acquisition uses the public Notino.fr storefront directly.

## Configuration

Set `APISH_API_KEY` in the application environment. Do not commit the key, add it to source control, or place it in a workflow file.

The provider is not enabled by production configuration. The active connector does not require an API key and does not fall back to API.SH.

## Request and cost bounds

- One Notino search request per product search.
- Up to three product-detail requests for matching perfume candidates.
- Country is fixed to `fr`, matching the existing Notino.fr connector.
- API.SH documents one credit per endpoint call.
- Product-detail variant prices must be EUR, have a valid Notino.fr product URL, and match the product identity.
- A requested size must match a returned variant size. Ambiguous sizes are not silently substituted.
- API errors do not make a product unavailable; the existing direct fallback remains available.

## Data and attribution

API.SH is an independent third-party provider, not an official Notino API. Returned prices and stock are public storefront data and may change. Affiliate attribution is not supplied by this provider; do not label these URLs as CJ affiliate links.

Documentation: https://api.sh/docs/notino-search and https://api.sh/docs/notino-product.
