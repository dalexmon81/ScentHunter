# Notino public storefront connector — acceptance boundary

The replacement adapter is `app.connectors.notino_public.NotinoPublicStorefrontConnector`.

## Source and limits
- Uses Notino.fr public search HTML and public product pages only.
- Parses the existing Notino scraper's HTML/JSON-LD evidence.
- Checks `robots.txt` before requests, uses a low request rate, and does not follow redirects.
- HTTP 403/429 and upstream 5xx fail closed. No proxy, browser automation, CAPTCHA handling, API.SH, affiliate feed, or credential fallback is permitted.
- Discovery requires operator-approved semicolon-separated search seeds in `SCENTHUNTER_DISCOVERY_QUERIES_NOTINO`.

## Important limitation
Notino's public search pages may refuse automated requests. If the direct storefront returns 403/429, the connector reports the refusal and does not attempt to evade it. A successful offline test is not proof of live Notino access.

## Rollout gate
This connector is intentionally not registered in the production worker yet. Before cutover, run a bounded live acceptance check in an isolated environment and verify:
1. robots policy allows the exact public paths;
2. search discovers product URLs on Notino.fr;
3. destination product pages expose price, explicit EUR currency, and explicit stock;
4. GTIN/SKU/size/concentration are retained when supplied;
5. 403/429 stop the run cleanly;
6. no CJ variables or modules are imported;
7. persistence creates StoreProduct/Offer/PriceHistory correctly in the isolated database.

Only after all gates pass should `notino_runtime.py` switch to this connector. Keep the old adapter available for rollback until cutover is accepted.
