"""Direct Notino.fr storefront connector for the PostgreSQL catalog worker.

Discovery uses bounded public storefront search; fetch and refresh independently
read the discovered product page. This connector has no CJ/VIV dependency.
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from app.connectors.base import ConnectorUnavailable, DiscoveredProduct, DiscoveryPage, StoreConnector
from scrapers.notino import scraper


class NotinoPublicStorefrontConnector(StoreConnector):
    store_key = "notino"
    # Discovery seeds are deliberately broader than a handful of hero products.
    # Operators can replace them per deployment with the SCENTHUNTER_DISCOVERY_QUERIES_NOTINO
    # setting; the default still remains bounded and retailer-specific.
    DEFAULT_QUERIES = (
        "parfum",
        "eau de parfum",
        "eau de toilette",
        "eau de cologne",
        "extrait de parfum",
        "Dior Sauvage Parfum",
        "Dior Sauvage Eau de Parfum",
        "Dior Sauvage Eau de Toilette",
        "Dior Sauvage Elixir",
        "Dior parfum",
        "Chanel parfum",
        "Yves Saint Laurent parfum",
        "Giorgio Armani parfum",
        "Lancôme parfum",
        "Guerlain parfum",
        "Hermès parfum",
        "Jean Paul Gaultier parfum",
        "Prada parfum",
        "Valentino parfum",
        "Versace parfum",
        "Rabanne parfum",
        "Givenchy parfum",
        "Burberry parfum",
        "Maison Margiela parfum",
        "Tom Ford parfum",
        "Carolina Herrera parfum",
        "Narciso Rodriguez parfum",
        "Azzaro parfum",
        "Montblanc parfum",
    )

    def __init__(self) -> None:
        super().__init__()
        self._candidates: dict[str, dict[str, Any]] = {}
        self._discovery_diagnostics: list[dict[str, Any]] = []
        self._snapshot: tuple[dict[str, Any], ...] = ()
        self._snapshot_at = 0.0
        self._snapshot_ttl_seconds = 900
        self._snapshot_lock = threading.Lock()

    @staticmethod
    def _brand_from_url_title(url: str, name: str) -> str:
        """Use a URL brand slug only when the product title repeats that prefix."""
        try:
            segment = urlparse(url).path.strip("/").split("/", 1)[0]
        except ValueError:
            return ""
        slug_words = [word for word in re.split(r"[-_]+", segment) if word]
        if not slug_words or not name:
            return ""
        slug_prefix = " ".join(slug_words)
        # Retailer promotions can precede the brand ("Black Friday Armani...").
        # Accept the URL brand slug only when the same phrase occurs as a
        # whole-word sequence in the product title.
        match = re.search(
            rf"(?<!\w){re.escape(slug_prefix)}(?!\w)",
            str(name),
            flags=re.IGNORECASE,
        )
        return match.group(0) if match else ""

    def _queries(self) -> tuple[str, ...]:
        raw = os.environ.get("SCENTHUNTER_DISCOVERY_QUERIES_NOTINO", "")
        values = tuple(dict.fromkeys(item.strip() for item in raw.split(";") if item.strip()))
        return values or self.DEFAULT_QUERIES

    @staticmethod
    def _discover_query(query: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Search Notino's public HTML endpoints directly; never use a proxy."""
        previous_limits = (scraper.TIMEOUT, scraper.RETRY_COUNT)
        scraper.TIMEOUT, scraper.RETRY_COUNT = 4, 0
        session = scraper._new_session()
        diagnostics: dict[str, Any] = {
            "strategy": "direct-html+jsonld-only",
            "direct": [],
            "reader": [],
            "sitemap_used": False,
        }
        candidates: dict[str, dict[str, Any]] = {}
        try:
            for search_url in scraper._search_urls(query):
                try:
                    response = scraper._request(session, search_url, reader=False)
                    found = scraper.extract_candidates_from_html(response.text or "", query)
                    diagnostics["direct"].append({
                        "url": search_url,
                        "status": response.status_code,
                        "candidates": len(found),
                    })
                    for candidate in found:
                        if not isinstance(candidate, Mapping):
                            continue
                        url = scraper._allowed_url(str(candidate.get("url") or ""), scraper.BASE_URL)
                        if url:
                            candidates.setdefault(url, dict(candidate))
                except Exception as exc:
                    diagnostics["direct"].append({
                        "url": search_url,
                        "status": getattr(getattr(exc, "response", None), "status_code", None),
                        "candidates": 0,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
            return list(candidates.values()), diagnostics
        finally:
            session.close()
            scraper.TIMEOUT, scraper.RETRY_COUNT = previous_limits

    def _load_snapshot_sync(self) -> tuple[dict[str, Any], ...]:
        """Build one bounded search snapshot and reuse it across pagination pages."""
        with self._snapshot_lock:
            now = time.monotonic()
            if self._snapshot_at and now - self._snapshot_at < self._snapshot_ttl_seconds:
                return self._snapshot

            candidates: dict[str, dict[str, Any]] = {}
            diagnostics_rows: list[dict[str, Any]] = []
            successful_queries = 0
            for query in self._queries():
                rows, diagnostics = self._discover_query(query)
                direct = diagnostics.get("direct", [])
                query_verified = any(
                    isinstance(item, Mapping) and item.get("status") == 200
                    for item in direct
                )
                if query_verified:
                    successful_queries += 1
                diagnostics_rows.append({
                    "query": query,
                    "candidate_count": len(rows),
                    "strategy": diagnostics.get("strategy"),
                    "direct": direct,
                    "reader": diagnostics.get("reader", []),
                    "sitemap_used": diagnostics.get("sitemap_used", False),
                    "sitemap_error": diagnostics.get("sitemap_error"),
                    "known_product_seed": diagnostics.get("known_product_seed"),
                })
                for candidate in rows:
                    url = scraper._allowed_url(
                        str(candidate.get("url") or ""), scraper.BASE_URL
                    )
                    if not url:
                        continue
                    row = dict(candidate)
                    name = str(row.get("name") or "").strip()
                    if scraper._has_non_perfume_marker(name):
                        continue
                    if not row.get("brand"):
                        brand = self._brand_from_url_title(url, name)
                        if brand:
                            row["brand"] = brand
                    row["query"] = query
                    candidates.setdefault(url, row)

            if successful_queries == 0:
                self._discovery_diagnostics = diagnostics_rows
                raise ConnectorUnavailable(
                    "notino_public_discovery_unavailable: no search query returned HTTP 200"
                )
            if not candidates:
                self._discovery_diagnostics = diagnostics_rows
                raise ConnectorUnavailable(
                    "notino_public_discovery_unverified: search pages returned no product candidates"
                )

            self._discovery_diagnostics = diagnostics_rows
            self._snapshot = tuple(candidates.values())
            self._snapshot_at = time.monotonic()
            return self._snapshot

    async def discover_products(
        self, *, cursor: str | None = None, limit: int = 100
    ) -> Sequence[DiscoveredProduct]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        if cursor is not None and (
            isinstance(cursor, bool) or not str(cursor).isdigit()
        ):
            raise ValueError("cursor must be a non-negative integer")
        offset = int(cursor or "0")

        ordered = await asyncio.to_thread(self._load_snapshot_sync)
        page = ordered[offset:offset + limit]
        discovered: list[DiscoveredProduct] = []
        for candidate in page:
            url = str(candidate["url"])
            self._candidates[url] = candidate
            discovered.append(DiscoveredProduct(
                external_product_id=url,
                product_url=url,
                raw_payload={
                    "url": url,
                    "name": candidate.get("name"),
                    "brand": candidate.get("brand"),
                    "query": candidate.get("query"),
                    "source": "notino_public_storefront",
                },
            ))
        return tuple(discovered)

    async def discover_page(
        self, *, cursor: str | None = None, limit: int = 100
    ) -> DiscoveryPage:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        try:
            offset = int(cursor or "0")
        except (TypeError, ValueError):
            raise ValueError("cursor must be a non-negative integer") from None
        if offset < 0:
            raise ValueError("cursor must be a non-negative integer")

        snapshot = await asyncio.to_thread(self._load_snapshot_sync)
        page = snapshot[offset:offset + limit]
        items: list[DiscoveredProduct] = []
        for candidate in page:
            url = str(candidate["url"])
            self._candidates[url] = candidate
            items.append(DiscoveredProduct(
                external_product_id=url,
                product_url=url,
                raw_payload={
                    "url": url,
                    "name": candidate.get("name"),
                    "brand": candidate.get("brand"),
                    "query": candidate.get("query"),
                    "source": "notino_public_storefront",
                },
            ))
        next_offset = offset + len(items)
        has_more = next_offset < len(snapshot)
        return DiscoveryPage(
            items=tuple(items),
            next_cursor=str(next_offset) if has_more else None,
            has_more=has_more,
        )

    def _fetch_sync(self, url: str, candidate: Mapping[str, Any]) -> Mapping[str, Any] | None:
        safe_url = scraper._allowed_url(url, scraper.BASE_URL)
        if not safe_url or safe_url.rstrip("/") != url.rstrip("/"):
            raise ValueError("Notino external_product_id must be a safe HTTPS Notino.fr product URL")
        parsed = urlparse(safe_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"www.notino.fr", "notino.fr"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            raise ValueError("Notino external_product_id must be an HTTPS Notino.fr product URL")
        query = str(candidate.get("query") or candidate.get("name") or scraper._slug_name(url)).strip()
        if not query:
            query = scraper._slug_name(url)
        previous_limits = (scraper.TIMEOUT, scraper.RETRY_COUNT)
        scraper.TIMEOUT, scraper.RETRY_COUNT = 4, 0
        session = scraper._new_session()
        try:
            # Fetch the exact product page directly. A blocked request stays
            # blocked; no Jina, proxy, feed or alternate reader is attempted.
            response = scraper._request(session, safe_url, reader=False)
            final_url = scraper._allowed_url(str(response.url or safe_url), scraper.BASE_URL)
            if not final_url or final_url.rstrip("/") != safe_url.rstrip("/"):
                return None
            result = scraper._parse_product(final_url, response.text or "", query)
        except Exception as exc:
            raise ConnectorUnavailable(
                f"Notino direct product fetch failed: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            session.close()
            scraper.TIMEOUT, scraper.RETRY_COUNT = previous_limits

        if not isinstance(result, Mapping):
            return None
        result = dict(result)
        if not result.get("brand"):
            brand = str(candidate.get("brand") or "").strip()
            if not brand:
                brand = self._brand_from_url_title(
                    safe_url, str(result.get("name") or candidate.get("name") or "")
                )
            if brand:
                result["brand"] = brand
        result_url = scraper._allowed_url(str(result.get("url") or ""), scraper.BASE_URL)
        if not result_url or result_url.rstrip("/") != safe_url.rstrip("/"):
            return None

        captured_at = datetime.now(timezone.utc).isoformat()
        price = scraper._price(result.get("price_num") or result.get("price"))
        if price is None:
            return None
        availability = str(result.get("availability") or "").strip().lower()
        if availability in {"in stock", "instock", "available"}:
            availability = "in_stock"
        elif availability in {"out of stock", "outofstock", "unavailable"}:
            availability = "out_of_stock"
        else:
            availability = "unknown"

        return {
            **result,
            "external_product_id": safe_url,
            "product_url": safe_url,
            "url": safe_url,
            "price": f"{price:.2f}",
            "currency": "EUR",
            "currency_explicit": result.get("currency_explicit") is True,
            "availability": availability,
            "captured_at": captured_at,
            "source": "notino_public_storefront",
        }

    async def fetch_product(self, external_product_id: str) -> Mapping[str, Any] | None:
        url = str(external_product_id or "").strip()
        if not url:
            raise ValueError("external_product_id is required")
        candidate = self._candidates.get(url) or {
            "url": url,
            "name": scraper._slug_name(url),
            "query": scraper._slug_name(url),
            "source": "known-product-url",
        }
        return await asyncio.to_thread(self._fetch_sync, url, candidate)

    async def fetch_offers(self, product_key: str) -> Sequence[Mapping[str, Any]]:
        row = await self.fetch_product(product_key)
        return (row,) if isinstance(row, Mapping) else ()

    async def fetch_price_and_stock(self, offer_id: str) -> Mapping[str, Any]:
        row = await self.fetch_product(offer_id)
        if not isinstance(row, Mapping):
            raise LookupError("notino_public_product_not_found_or_unverified")
        return {
            "external_product_id": row["external_product_id"],
            "product_url": row["product_url"],
            "url": row["url"],
            "price": row["price"],
            "currency": row["currency"],
            "currency_explicit": row["currency_explicit"],
            "availability": row["availability"],
            "name": row.get("name"),
            "brand": row.get("brand"),
            "size_ml": row.get("size_ml") or row.get("sizeml"),
            "concentration": row.get("concentration"),
            "gtin": row.get("gtin"),
            "sku": row.get("sku"),
            "captured_at": row["captured_at"],
            "source": row["source"],
            "raw_record": dict(row),
        }

    def validate_offer(self, offer: Mapping[str, Any]):
        base = super().validate_offer(offer)
        errors = list(base.errors)
        if offer.get("currency_explicit") is not True:
            errors.append("currency_not_explicit")
        size = offer.get("size_ml")
        try:
            size_value = float(size)
            if not 1 <= size_value <= 10000:
                errors.append("invalid_or_missing_size")
        except (TypeError, ValueError):
            errors.append("invalid_or_missing_size")
        if not str(offer.get("concentration") or "").strip():
            errors.append("concentration_not_explicit")
        if not str(offer.get("brand") or offer.get("brand_raw") or "").strip():
            errors.append("brand_not_explicit")
        from app.connectors.base import ConnectorValidation
        return ConnectorValidation(valid=not errors, errors=tuple(errors))

    def parse_raw(self, raw: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(raw, Mapping):
            raise TypeError("raw must be a mapping")
        return {
            "raw_name": raw.get("name") or raw.get("title"),
            "brand_raw": raw.get("brand"),
            "size_ml": raw.get("size_ml") or raw.get("sizeml"),
            "concentration": raw.get("concentration"),
            "price": raw.get("price"),
            "currency": raw.get("currency"),
            "availability": raw.get("availability"),
            "product_url": raw.get("product_url") or raw.get("url"),
            "url": raw.get("url") or raw.get("product_url"),
            "external_product_id": raw.get("external_product_id"),
            "gtin": raw.get("gtin"),
            "sku": raw.get("sku"),
            "source": "notino_public_storefront",
            "currency_explicit": raw.get("currency_explicit") is True,
            "captured_at": raw.get("captured_at"),
            "raw_payload": {"public_page": dict(raw)},
        }
