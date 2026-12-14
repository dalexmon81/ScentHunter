"""Dedupe visible offers: one offer per (store, variant).

Live evidence 13 Dec 2026 ~03:48 CET:
- Sabina Azzaro EDT Intense 50ml twice: /es/.../22609-...html 47.45
  (captured 02:31 UTC) and /it/.../22609-...html 49.35 (11:26 UTC)
  — same store, same variant, same retailer product id, locale path
  differs. Two prices for one listing is a comparator lie.
- Easycosmetic Dior Sauvage EDT 60ml twice: ...vapo.aspx?variant=34902
  and ...vapo.aspx (no variant) same price, captured 11s apart.

Rules (presentation + ingestion share canonical_url):
- group key is (store_slug/store, variant_id): for our retailers one
  listing per variant; locale mirrors and variant-param mirrors are
  the same offer, never two.
- winner: freshest captured_at; tie -> URL with explicit variant
  param (unambiguous format), then lowest total/price, then
  canonical locale path, then URL string (deterministic).
- canonical_url normalises www/apex, locale path segment, tracking
  params and trailing slash for identity comparisons; the variant
  param is KEPT (it selects the format on Easycosmetic).
- Nothing is invented or repriced: dedupe only drops mirrors.
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

LOCALE_SEGMENTS = {"es", "it", "fr", "de", "nl", "en", "pt", "pl", "cs", "sk", "hu", "ro"}
TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term",
                   "utm_content", "gclid", "fbclid", "ref", "affiliate"}


def canonical_url(url: str) -> str:
    parsed = urlparse(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    segments = [s for s in parsed.path.split("/") if s]
    # Drop a leading locale segment only (Sabina /es/ vs /it/ mirrors);
    # deeper segments are product identity, never touched.
    if segments and segments[0].lower() in LOCALE_SEGMENTS:
        segments = segments[1:]
    path = "/" + "/".join(segments)
    query = [(k, v) for k, v in parse_qsl(parsed.query)
             if k.lower() not in TRACKING_PARAMS]
    query.sort()
    return urlunparse((parsed.scheme.lower() or "https", host, path,
                       "", urlencode(query), ""))


def _captured_ts(offer: dict) -> float:
    value = offer.get("captured_at")
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _price(offer: dict) -> float:
    for key in ("total_price", "price"):
        try:
            if offer.get(key) is not None:
                return float(offer[key])
        except (TypeError, ValueError):
            pass
    return float("inf")


def _winner_key(offer: dict):
    url = str(offer.get("url") or offer.get("product_url") or "")
    return (
        -_captured_ts(offer),                 # freshest first
        0 if "variant=" in url else 1,        # explicit format wins ties
        _price(offer),                        # then cheapest
        canonical_url(url),                   # deterministic
    )


def dedupe_offers(offers: list[dict]) -> tuple[list[dict], int]:
    """One offer per (store, variant). Returns (kept, dropped_count).

    Offers without variant_id fall back to (store, canonical_url) so
    unidentified rows are never merged across different products.
    Input order of first appearance is preserved for kept offers.
    """
    groups: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for offer in offers or []:
        store = str(offer.get("store_slug") or offer.get("store") or "").strip().lower()
        variant = str(offer.get("variant_id") or "").strip()
        if variant:
            key = (store, "variant", variant)
        else:
            key = (store, "url", canonical_url(
                offer.get("url") or offer.get("product_url") or ""))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(offer)
    kept, dropped = [], 0
    for key in order:
        rows = sorted(groups[key], key=_winner_key)
        kept.append(rows[0])
        dropped += len(rows) - 1
    return kept, dropped
