"""Read-only check of the authorized Notino.fr CJ/VIV product feed.

Downloads the daily CJ export and parses it with the existing parser in
``backend/scrapers/notino/affiliate_feed.py`` (``parse_feed``). This script
is intentionally read-only:

- it never opens a database (no ``make_engine``, no SQLite, no Neon);
- it never persists anything (no ``IngestionRun``, no ``Offer``, no
  ``import_configured_feed`` / ``import_feed_bytes``);
- it never touches Fly.io and never triggers a deploy.

Download reuses the feed module's own helper (``_fetch_feed``), so the
credential handling (``NOTINO_CJ_FEED_USERNAME`` / ``NOTINO_CJ_FEED_PASSWORD``,
fallback ``CJ_HTTP_USERNAME`` / ``CJ_HTTP_PASSWORD``) and the stable error
codes are identical to the production import path.

Only aggregate counters are printed: downloaded bytes, records scanned,
eligible records, rejection reasons and availability counts. No product
titles, URLs, prices or credentials are printed.

Exit code 0: download + parse succeeded and at least one eligible offer
was found.
Exit code 1: ``NOTINO_CJ_FEED_CHECK=FAIL error=<code>``, where <code> is
the exact feed error, e.g. ``notino_feed_credentials_missing``,
``notino_feed_auth_denied``, ``notino_feed_http_404`` or
``no_valid_priced_fr_offers``.
"""

from __future__ import annotations

import json
import sys
from collections import Counter

from scrapers.notino import affiliate_feed as feed

# Informational proof match only: the feed is NOT failed if this product
# is absent (the catalogue changes daily). GTIN from the existing feed
# regression fixture (French Avenue Liquid Brun EDP 100 ml).
PROOF_GTIN = "6291108730001"


def summarize(data: bytes) -> dict:
    """Parse downloaded feed bytes and return aggregate counters only."""
    stats: dict = {}
    offers = feed.parse_feed(data, stats=stats)
    availability = Counter(offer.availability for offer in offers)
    return {
        "download_bytes": len(data),
        "products_read": stats.get("products_read", 0),
        "valid_items": stats.get("valid_items", 0),
        "valid_links": stats.get("valid_links", 0),
        "rejected_items": stats.get("rejected_items", 0),
        "rejection_reasons": stats.get("rejection_reasons", {}),
        "eligible_offers": len(offers),
        "availability": dict(availability),
        "offers_with_gtin": sum(1 for offer in offers if offer.gtin),
        "offers_with_source_updated_at": sum(
            1 for offer in offers if offer.source_updated_at
        ),
        "proof_match_found": any(offer.gtin == PROOF_GTIN for offer in offers),
    }


def main() -> int:
    try:
        data = feed._fetch_feed()
    except feed.FeedImportError as exc:
        print(f"NOTINO_CJ_FEED_CHECK=FAIL error={exc}", file=sys.stderr)
        return 1
    try:
        report = summarize(data)
    except feed.FeedImportError as exc:
        print(f"NOTINO_CJ_FEED_CHECK=FAIL error={exc}", file=sys.stderr)
        return 1
    if report["eligible_offers"] == 0:
        print(
            "NOTINO_CJ_FEED_CHECK=FAIL error=no_valid_priced_fr_offers "
            f"download_bytes={report['download_bytes']} "
            f"products_read={report['products_read']} "
            f"rejected_items={report['rejected_items']} "
            f"rejection_reasons={json.dumps(report['rejection_reasons'], sort_keys=True)}",
            file=sys.stderr,
        )
        return 1
    print("NOTINO_CJ_FEED_CHECK=PASS")
    print(f"download_bytes={report['download_bytes']}")
    print(f"products_read={report['products_read']}")
    print(f"valid_items={report['valid_items']}")
    print(f"valid_links={report['valid_links']}")
    print(f"rejected_items={report['rejected_items']}")
    print(
        "rejection_reasons="
        + json.dumps(report["rejection_reasons"], sort_keys=True)
    )
    print(f"eligible_offers={report['eligible_offers']}")
    print(
        "availability="
        + json.dumps(report["availability"], sort_keys=True)
    )
    print(f"offers_with_gtin={report['offers_with_gtin']}")
    print(
        "offers_with_source_updated_at="
        f"{report['offers_with_source_updated_at']}"
    )
    print(f"proof_match_found={str(report['proof_match_found']).lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
