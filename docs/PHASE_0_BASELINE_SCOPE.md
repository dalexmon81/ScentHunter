# Phase 0 baseline scope

## Active retailers

The operational Phase 0 baseline covers exactly these nine retailers:

- bplatz
- deloox
- easycosmetic
- notino
- orioudh
- parfumcity
- parfumzentrum
- perfumemarket
- sabina

The report includes one operational status row for every active retailer.
Only rows with a populated source count as persisted offers; zero-offer status
rows are never counted as offers. The report must show zero counts explicitly
rather than hide retailers with no indexed data. Notino must contribute at
least one real persisted offer acquired from its public Notino.fr storefront
through the Catalog-First discovery/fetch worker.

## Store scope

Only the nine retailers listed above are part of Phase 0. Amazon DE and Amazon
FR have been removed from the operational store registry, scraper adapters,
catalog discovery, refresh and resynchronization jobs, baseline worker and
smoke worker. They are not scheduled or checked as required retailers.

The baseline CSV must contain rows from exactly these nine retailers and no
other store keys.

## Notino source policy

Notino.fr discovery and offer extraction use the public French storefront:
bounded search queries, candidate product URLs, and a second read of each
individual product page to verify product identity, EUR price, bottle size and
explicit availability. The worker stages the raw page evidence and sends it
through the same canonical matching, validation and offer-persistence path as
the other Catalog-First connectors.

The connector does not call the CJ/VIV feed, does not use CJ click URLs, and
does not publish an offer from a search-result card alone. A product-page
observation timestamp is recorded when the page is fetched; it is not
misrepresented as a retailer-authored product-update timestamp. Public search
results without explicit price currency or stock remain unpublished. The
quality gate requires at least one actual persisted Notino offer before the
baseline can pass.

## CSV grain and quality

The baseline is one row per distinct retailer offer, retaining canonical
product and variant matches where evidence supports them. It includes the
retailer, canonical product/variant IDs, fragrance identity, concentration,
size, GTIN, retailer product ID, offer URL, price, currency, availability,
capture time, source, match confidence/status and offer-validity flag.

The quality workflow checks the exact nine-store scope, non-empty offers for
every active retailer, the offer-level schema, HTTPS offer URLs, declared
Amazon exclusions and duplicate offer keys. It does not accept an aggregate
store-only CSV.
