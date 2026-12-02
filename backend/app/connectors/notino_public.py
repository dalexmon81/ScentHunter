"""Direct, read-only Notino.fr storefront connector.

This adapter deliberately uses only Notino's public storefront pages. It does
not import the CJ/VIV feed, affiliate credentials, third-party scraping APIs,
or browser automation. HTTP 403/429 responses are treated as an upstream block:
the connector fails closed and never attempts to evade it.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

from app.connectors.base import ConnectorUnavailable, DiscoveredProduct, StoreConnector
from scrapers.notino import scraper as notino_scraper


_USER_AGENT = "ScentHunter/1.0"
_ALLOWED_HOSTS = {"www.notino.fr", "notino.fr"}
_PRODUCT_ID_RE = re.compile(r"/p-(\d+)(?:/|$)", re.I)


class NotinoPublicStorefrontConnector(StoreConnector):
    """Query-driven Notino.fr connector using public HTML and product JSON-LD."""

    store_key = "notino"

    def __init__(
        self,
        *,
        queries: Sequence[str] | None = None,
        search_func: Callable[[str], Sequence[Mapping[str, Any]]] | None = None,
        fetch_func: Callable[[str, str], Mapping[str, Any] | None] | None = None,
        cache_ttl_seconds: int = 900,
        min_request_interval_seconds: float = 2.0,
        timeout_seconds: float = 12.0,
    ) -> None:
        super().__init__()
        if cache_ttl_seconds < 0 or min_request_interval_seconds < 0 or timeout_seconds <= 0:
            raise ValueError("invalid Notino connector timing configuration")
        self._queries_override = tuple(dict.fromkeys(
            str(value).strip() for value in (queries or ()) if str(value).strip()
        ))
        self._search_func = search_func or self._search_public_storefront
        self._fetch_func = fetch_func or self._fetch_public_product
        self._cache_ttl = cache_ttl_seconds
        self._min_interval = min_request_interval_seconds
        self._timeout = timeout_seconds
        self._last_request_at = 0.0
        self._request_lock = threading.Lock()
        self._snapshot: tuple[dict[str, Any], ...] = ()
        self._snapshot_by_url: dict[str, dict[str, Any]] = {}
        self._cached_at = 0.0
        self._snapshot_lock = asyncio.Lock()
        self._robots: RobotFileParser | None = None
        self._robots_checked_at = 0.0

    def _queries(self) -> tuple[str, ...]:
        if self._queries_override:
            return self._queries_override
        key = "SCENTHUNTER_DISCOVERY_QUERIES_NOTINO"
        values = tuple(dict.fromkeys(
            item.strip() for item in os.environ.get(key, "").split(";") if item.strip()
        ))
        if not values:
            raise ValueError(
                f"{key} must contain semicolon-separated operator-approved perfume queries"
            )
        return values

    def _throttle(self) -> None:
        with self._request_lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request_at = time.monotonic()

    def _robots_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
            return False
        now = time.monotonic()
        if self._robots is None or now - self._robots_checked_at > 3600:
            robots_url = f"https://{parsed.hostname}/robots.txt"
            self._throttle()
            try:
                response = requests.get(
                    robots_url,
                    headers={"User-Agent": _USER_AGENT, "Accept": "text/plain"},
                    timeout=self._timeout,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                raise ConnectorUnavailable(
                    f"Notino robots policy could not be checked: {type(exc).__name__}"
                ) from exc
            if 300 <= response.status_code <= 399:
                raise ConnectorUnavailable(
                    "Notino robots policy endpoint redirected; redirect is not followed"
                )
            if 500 <= response.status_code <= 599:
                raise ConnectorUnavailable(
                    f"Notino robots policy endpoint returned HTTP {response.status_code}"
                )
            parser = RobotFileParser()
            parser.set_url(robots_url)
            if 200 <= response.status_code <= 299:
                parser.parse(response.text.splitlines())
            else:
                # RFC 9309 treats 4xx robots responses as unavailable; crawling
                # is permitted. Redirects are not followed to avoid scope drift.
                parser.parse([])
            self._robots = parser
            self._robots_checked_at = now
        return bool(self._robots and self._robots.can_fetch(_USER_AGENT, url))

    def _get_html(self, url: str) -> str:
        if not self._robots_allowed(url):
            raise ConnectorUnavailable("Notino robots.txt disallows this public URL")
        self._throttle()
        try:
            response = requests.get(
                url,
                headers={
                    "User-Agent": _USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "fr-FR,fr;q=0.9",
                },
                timeout=self._timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ConnectorUnavailable(
                f"Notino public storefront request failed: {type(exc).__name__}"
            ) from exc
        if response.status_code in {403, 429}:
            raise ConnectorUnavailable(
                f"Notino public storefront refused the request (HTTP {response.status_code})"
            )
        if response.status_code >= 500:
            raise ConnectorUnavailable(
                f"Notino public storefront returned HTTP {response.status_code}"
            )
        if response.status_code != 200:
            raise LookupError(f"Notino public page returned HTTP {response.status_code}")
        if not response.url.startswith("https://www.notino.fr/") and not response.url.startswith("https://notino.fr/"):
            raise ConnectorUnavailable("Notino redirected outside its approved storefront")
        return response.text or ""

    def _search_public_storefront(self, query: str) -> Sequence[Mapping[str, Any]]:
        # Direct storefront HTML only. No Jina, CJ, API.SH or browser fallback.
        search_url = notino_scraper._search_urls(query)[0]
        html = self._get_html(search_url)
        candidates = notino_scraper._html_candidates(html, query)
        rows: list[dict[str, Any]] = []
        for candidate in candidates:
            url = notino_scraper._allowed_url(str(candidate.get("url") or ""))
            if not url:
                continue
            rows.append({
                "external_product_id": url,
                "product_url": url,
                "name": candidate.get("name"),
                "brand": candidate.get("brand"),
                "candidate": dict(candidate),
            })
        return rows

    def _fetch_public_product(self, url: str, query: str) -> Mapping[str, Any] | None:
        safe_url = notino_scraper._allowed_url(url)
        if not safe_url or safe_url != url:
            raise ValueError("Notino product URL is not canonical or approved")
        html = self._get_html(safe_url)
        parsed = notino_scraper._parse_product(safe_url, html, query)
        if not isinstance(parsed, Mapping):
            return None
        captured_at = datetime.now(timezone.utc).isoformat()
        lowered_html = html.casefold()
        currency_explicit = bool(
            re.search(r"pricecurrency.{0,40}eur", lowered_html)
            or re.search(r"(?:€\\s*\\d|\\d[\\d.,]*\\s*€)", html)
        )
        external_id = safe_url
        return {
            **dict(parsed),
            "external_product_id": external_id,
            "product_url": safe_url,
            "url": safe_url,
            "currency": "EUR",
            "currency_explicit": currency_explicit,
            "source": "notino_public_storefront",
            "captured_at": captured_at,
            "raw_payload": {
                "source_url": safe_url,
                "captured_at": captured_at,
                "page_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
                "structured_identity": {
                    "name": parsed.get("name"),
                    "brand": parsed.get("brand"),
                    "gtin": parsed.get("gtin"),
                    "sku": parsed.get("sku"),
                },
                "offer_evidence": {
                    "price": parsed.get("price_num"),
                    "currency": "EUR" if currency_explicit else None,
                    "availability": parsed.get("availability"),
                },
            },
        }

    def _query_for_url(self, url: str, record: Mapping[str, Any] | None = None) -> str:
        name = str((record or {}).get("name") or "").strip()
        if name:
            return name
        slug = notino_scraper._slug_name(url)
        return re.sub(r"[-_]+", " ", slug).strip()

    def _build_snapshot(self) -> tuple[dict[str, Any], ...]:
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for query in self._queries():
            try:
                batch = self._search_func(query)
            except ConnectorUnavailable:
                raise
            except (requests.RequestException, TimeoutError, ConnectionError) as exc:
                raise ConnectorUnavailable(
                    f"Notino direct discovery failed: {type(exc).__name__}"
                ) from exc
            if not isinstance(batch, Sequence) or isinstance(batch, (str, bytes)):
                raise ConnectorUnavailable("Notino direct discovery returned malformed results")
            for source in batch:
                if not isinstance(source, Mapping):
                    continue
                url = notino_scraper._allowed_url(
                    str(source.get("product_url") or source.get("url") or "")
                )
                if not url or url in seen:
                    continue
                product_id = _PRODUCT_ID_RE.search(url)
                if not product_id:
                    continue
                seen.add(url)
                row = dict(source)
                row.update({
                    "external_product_id": url,
                    "product_url": url,
                    "url": url,
                    "discovery_query": query,
                })
                rows.append(row)
        return tuple(rows)

    async def _get_snapshot(self, *, force: bool = False) -> tuple[dict[str, Any], ...]:
        if not force and self._snapshot and time.monotonic() - self._cached_at < self._cache_ttl:
            return self._snapshot
        async with self._snapshot_lock:
            if not force and self._snapshot and time.monotonic() - self._cached_at < self._cache_ttl:
                return self._snapshot
            try:
                snapshot = await asyncio.to_thread(self._build_snapshot)
            except (ConnectorUnavailable, ValueError):
                raise
            except Exception as exc:
                raise ConnectorUnavailable(
                    f"Notino direct discovery failed: {type(exc).__name__}"
                ) from exc
            self._snapshot = snapshot
            self._snapshot_by_url = {row["external_product_id"]: row for row in snapshot}
            self._cached_at = time.monotonic()
            return snapshot

    async def discover_products(
        self, *, cursor: str | None = None, limit: int = 100
    ) -> Sequence[DiscoveredProduct]:
        if isinstance(limit, bool) or limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        try:
            offset = int(cursor or "0")
        except (TypeError, ValueError):
            raise ValueError("cursor must be a non-negative integer") from None
        if offset < 0:
            raise ValueError("cursor must be a non-negative integer")
        snapshot = await self._get_snapshot()
        return tuple(
            DiscoveredProduct(
                external_product_id=row["external_product_id"],
                product_url=row["product_url"],
                raw_payload=row,
            )
            for row in snapshot[offset:offset + limit]
        )

    async def fetch_product(self, external_product_id: str) -> Mapping[str, Any] | None:
        url = notino_scraper._allowed_url(str(external_product_id or "").strip())
        if not url:
            raise ValueError("external_product_id must be a Notino.fr product URL")
        cached = self._snapshot_by_url.get(url)
        query = self._query_for_url(url, cached)
        try:
            record = await asyncio.to_thread(self._fetch_func, url, query)
        except ConnectorUnavailable:
            raise
        except (requests.RequestException, TimeoutError, ConnectionError) as exc:
            raise ConnectorUnavailable(
                f"Notino public product fetch failed: {type(exc).__name__}"
            ) from exc
        if record is None:
            return None
        if not isinstance(record, Mapping):
            raise ConnectorUnavailable("Notino product parser returned malformed data")
        return dict(record)

    async def fetch_offers(self, product_key: str) -> Sequence[Mapping[str, Any]]:
        row = await self.fetch_product(product_key)
        return (row,) if isinstance(row, Mapping) else ()

    async def fetch_price_and_stock(self, offer_id: str) -> Mapping[str, Any]:
        row = await self.fetch_product(offer_id)
        if row is None:
            raise LookupError("notino_public_product_not_found")
        parsed = self.parse_raw(row)
        return {
            "external_product_id": row["external_product_id"],
            "product_url": parsed["product_url"],
            "url": parsed["product_url"],
            "price": parsed["price"],
            "currency": parsed["currency"],
            "currency_explicit": parsed["currency_explicit"],
            "availability": parsed["availability"],
            "captured_at": row.get("captured_at"),
            "source": "notino_public_storefront",
            "raw_payload": row.get("raw_payload") or {},
        }

    def parse_raw(self, raw: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(raw, Mapping):
            raise TypeError("raw must be a mapping")
        price = raw.get("price_num")
        if price is None:
            price = raw.get("price")
        try:
            amount = Decimal(str(price).replace("€", "").replace(",", ".").strip())
            if not amount.is_finite() or amount <= 0:
                amount = None
        except (InvalidOperation, TypeError, ValueError):
            amount = None
        availability = str(raw.get("availability") or "").strip().lower()
        if raw.get("available") is True or availability in {"in stock", "instock", "available"}:
            availability = "in_stock"
        elif raw.get("available") is False or availability in {"out of stock", "outofstock", "unavailable"}:
            availability = "out_of_stock"
        else:
            availability = "unknown"
        url = notino_scraper._allowed_url(
            str(raw.get("product_url") or raw.get("url") or "")
        )
        return {
            "external_product_id": str(raw.get("external_product_id") or url or ""),
            "raw_name": raw.get("name"),
            "brand_raw": raw.get("brand"),
            "size_ml": raw.get("size_ml") if raw.get("size_ml") is not None else raw.get("sizeml"),
            "concentration": raw.get("concentration"),
            "gtin": raw.get("gtin"),
            "sku": raw.get("sku"),
            "price": str(amount) if amount is not None else None,
            "currency": str(raw.get("currency") or "EUR").upper(),
            "currency_explicit": raw.get("currency_explicit") is True,
            "availability": availability,
            "product_url": url,
            "url": url,
            "image_url": raw.get("image"),
            "source": "notino_public_storefront",
            "captured_at": raw.get("captured_at"),
            "raw_payload": dict(raw.get("raw_payload") or {}),
        }

    def validate_offer(self, offer: Mapping[str, Any]):
        validation = super().validate_offer(offer)
        errors = list(validation.errors)
        if offer.get("currency_explicit") is not True:
            errors.append("currency_not_explicit")
        if offer.get("source") != "notino_public_storefront":
            errors.append("unexpected_source")
        from app.connectors.base import ConnectorValidation
        return ConnectorValidation(valid=not errors, errors=tuple(errors))
