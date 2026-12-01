"""Notino.fr public-storefront connector for Catalog-First ingestion.

Discovery and extraction use Notino's public search and product pages only.
This connector deliberately never imports or calls the CJ/VIV affiliate feed.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import unquote, urlparse

import requests

from app.connectors.base import ConnectorUnavailable, DiscoveredProduct, StoreConnector
from scrapers.notino import scraper


class NotinoPublicStorefrontConnector(StoreConnector):
    store_key = "notino"

    def __init__(self, *, scraper_module: Any | None = None, cache_ttl_seconds: int = 900):
        super().__init__()
        self._scraper = scraper_module or scraper
        self._cache_ttl = cache_ttl_seconds
        self._cached_at = 0.0
        self._snapshot: tuple[dict[str, Any], ...] = ()
        self._snapshot_lock = asyncio.Lock()

    @staticmethod
    def _queries() -> tuple[str, ...]:
        raw = os.environ.get("SCENTHUNTER_DISCOVERY_QUERIES_NOTINO", "")
        queries = tuple(dict.fromkeys(value.strip() for value in raw.split(";") if value.strip()))
        if not queries:
            raise ValueError(
                "SCENTHUNTER_DISCOVERY_QUERIES_NOTINO must contain operator-approved search queries"
            )
        return queries

    @staticmethod
    def _observed_at() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _to_record(self, item: Mapping[str, Any], query: str) -> dict[str, Any] | None:
        normalized = self._scraper._normalise_public_offer(dict(item), query)
        if not isinstance(normalized, Mapping):
            return None
        url = self._scraper._allowed_url(
            str(normalized.get("product_url") or normalized.get("url") or ""),
            self._scraper.BASE_URL,
        )
        if not url:
            return None
        raw_price = normalized.get("price_num")
        if raw_price is None:
            raw_price = normalized.get("price")
        try:
            amount = Decimal(str(raw_price).replace("€", "").replace("EUR", "").replace(",", ".").strip())
        except (InvalidOperation, TypeError, ValueError):
            return None
        if not amount.is_finite() or amount <= 0:
            return None
        availability = str(normalized.get("availability") or "").strip().lower()
        if availability not in {"in_stock", "out_of_stock"}:
            return None
        displayed_price = str(item.get("price") or "")
        currency_explicit = normalized.get("currency_explicit") is True or "€" in displayed_price
        if not currency_explicit or str(normalized.get("currency") or "").upper() != "EUR":
            return None
        return {
            "external_product_id": url,
            "title": str(normalized.get("name") or ""),
            "name": str(normalized.get("name") or ""),
            "brand": str(normalized.get("brand") or ""),
            "gtin": normalized.get("gtin"),
            "sku": normalized.get("sku"),
            "size_ml": normalized.get("size_ml"),
            "concentration": normalized.get("concentration"),
            "price": str(amount),
            "price_num": float(amount),
            "currency": "EUR",
            "currency_explicit": True,
            "availability": availability,
            "available": availability == "in_stock",
            "product_url": url,
            "url": url,
            "image": normalized.get("image"),
            "source": "notino_public_storefront",
            "offer_source": "notino_public_storefront",
            "observed_at": self._observed_at(),
            "raw_public_record": dict(item),
        }

    def _search_snapshot(self) -> tuple[dict[str, Any], ...]:
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for query in self._queries():
            try:
                raw_rows, diagnostics = self._scraper._search_public(query)
            except Exception as exc:
                raise ConnectorUnavailable(
                    f"Notino public storefront search failed: {type(exc).__name__}: {exc}"
                ) from exc
            if not isinstance(raw_rows, Sequence) or isinstance(raw_rows, (str, bytes)):
                raise ConnectorUnavailable("Notino public storefront returned malformed search results")
            for item in raw_rows:
                if not isinstance(item, Mapping):
                    continue
                record = self._to_record(item, query)
                if record is None:
                    continue
                external_id = record["external_product_id"]
                if external_id not in seen:
                    seen.add(external_id)
                    rows.append(record)
            if not raw_rows:
                direct = diagnostics.get("direct") if isinstance(diagnostics, Mapping) else []
                reader = diagnostics.get("reader") if isinstance(diagnostics, Mapping) else []
                attempts = list(direct or []) + list(reader or [])
                statuses = [
                    item.get("status") for item in attempts if isinstance(item, Mapping)
                ]
                # Do not let a retailer 429/403 enter the generic queue retry
                # loop. It is safer to stop this one discovery and require a
                # later operator-approved retry than to hammer the storefront.
                if 429 in statuses:
                    raise ValueError("notino_public_storefront_http_429")
                known_statuses = [status for status in statuses if status is not None]
                if known_statuses and all(status in {401, 403} for status in known_statuses):
                    raise ValueError("notino_public_storefront_access_blocked")
                successful = any(status == 200 for status in statuses)
                if not successful and attempts:
                    raise ConnectorUnavailable("Notino public storefront search endpoints unavailable")
        return tuple(rows)

    async def _get_snapshot(self, *, force: bool = False) -> tuple[dict[str, Any], ...]:
        if not force and self._snapshot and time.monotonic() - self._cached_at < self._cache_ttl:
            return self._snapshot
        async with self._snapshot_lock:
            if not force and self._snapshot and time.monotonic() - self._cached_at < self._cache_ttl:
                return self._snapshot
            try:
                snapshot = await asyncio.to_thread(self._search_snapshot)
            except (ConnectorUnavailable, ValueError):
                raise
            except Exception as exc:
                raise ConnectorUnavailable(
                    f"Notino public storefront discovery failed: {type(exc).__name__}: {exc}"
                ) from exc
            self._snapshot = snapshot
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

    def _query_for_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in {"www.notino.fr", "notino.fr"}:
            raise ValueError("Notino product URL must use the canonical HTTPS storefront")
        segments = [unquote(part) for part in parsed.path.split("/") if part]
        if segments and re.fullmatch(r"p-\d+", segments[-1], re.I):
            segments.pop()
        if len(segments) < 2:
            raise ValueError("Notino product URL does not contain a product slug")
        return " ".join(segments[1:]).replace("-", " ").strip()

    def _fetch_product_sync(self, external_product_id: str) -> dict[str, Any] | None:
        url = self._scraper._allowed_url(external_product_id, self._scraper.BASE_URL)
        if not url:
            raise ValueError("external_product_id must be a Notino.fr product URL")
        query = self._query_for_url(url)
        path_segments = [unquote(part) for part in urlparse(url).path.split("/") if part]
        brand = path_segments[0].replace("-", " ") if path_segments else ""
        candidate = {"url": url, "name": query, "brand": brand, "source": "known-product-url"}
        session = self._scraper._new_session()
        try:
            # First parse the exact retailer product page directly. The scraper's
            # direct parser binds price, stock and size to this URL, avoiding the
            # ambiguity of a page listing several sibling bottle sizes.
            try:
                response = self._scraper._request(session, url)
                item = self._scraper._parse_product(url, response.text or "", query)
            except requests.RequestException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status == 429:
                    raise ValueError("notino_public_product_http_429") from exc
                # The public reader is a transport fallback only. If it returns
                # multiple variants for one URL, fail closed rather than assign
                # a sibling's price/size to this product identifier.
                item = self._scraper._reader_product(
                    session, candidate, query, _allow_variants=False
                )
                if isinstance(item, list):
                    return None
            if not isinstance(item, Mapping):
                return None
            item_url = self._scraper._allowed_url(
                str(item.get("url") or item.get("product_url") or ""), self._scraper.BASE_URL
            )
            if item_url != url:
                return None
            record = self._to_record(item, query)
            if record is not None:
                record["external_product_id"] = url
                return record
            return None
        except requests.RequestException as exc:
            raise ConnectorUnavailable(
                f"Notino product page unavailable: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            session.close()

    async def fetch_product(self, external_product_id: str) -> Mapping[str, Any] | None:
        identifier = str(external_product_id or "").strip()
        if not identifier:
            raise ValueError("external_product_id is required")
        try:
            return await asyncio.to_thread(self._fetch_product_sync, identifier)
        except (ConnectorUnavailable, ValueError, LookupError):
            raise
        except Exception as exc:
            raise ConnectorUnavailable(
                f"Notino product extraction failed: {type(exc).__name__}: {exc}"
            ) from exc

    async def fetch_offers(self, product_key: str) -> Sequence[Mapping[str, Any]]:
        record = await self.fetch_product(product_key)
        return (record,) if isinstance(record, Mapping) else ()

    async def fetch_price_and_stock(self, offer_id: str) -> Mapping[str, Any]:
        record = await self.fetch_product(offer_id)
        if not isinstance(record, Mapping):
            raise LookupError("notino_public_product_not_found")
        parsed = self.parse_raw(record)
        return {
            "external_product_id": str(offer_id),
            "product_url": parsed["product_url"],
            "url": parsed["product_url"],
            "price": parsed["price"],
            "currency": parsed["currency"],
            "currency_explicit": parsed["currency_explicit"],
            "availability": parsed["availability"],
            "captured_at": parsed["observed_at"],
            "observed_at": parsed["observed_at"],
            "source": "notino_public_storefront",
            "raw_record": dict(record),
        }

    def parse_raw(self, raw: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(raw, Mapping):
            raise TypeError("raw must be a mapping")
        return {
            "external_product_id": str(raw.get("external_product_id") or raw.get("product_url") or ""),
            "raw_name": raw.get("title") or raw.get("name"),
            "brand_raw": raw.get("brand"),
            "size_ml": raw.get("size_ml"),
            "concentration": raw.get("concentration"),
            "gtin": raw.get("gtin"),
            "sku": raw.get("sku"),
            "price": str(raw.get("price") or ""),
            "currency": str(raw.get("currency") or "").upper(),
            "currency_explicit": raw.get("currency_explicit") is True,
            "availability": raw.get("availability"),
            "product_url": raw.get("product_url") or raw.get("url"),
            "url": raw.get("product_url") or raw.get("url"),
            "image_url": raw.get("image"),
            "source": "notino_public_storefront",
            "observed_at": raw.get("observed_at"),
            "raw_payload": dict(raw),
        }

    def validate_offer(self, offer: Mapping[str, Any]):
        validation = super().validate_offer(offer)
        errors = list(validation.errors)
        if offer.get("currency_explicit") is not True:
            errors.append("currency_not_explicit_in_notino_public_page")
        observed_at = offer.get("observed_at")
        if not observed_at:
            errors.append("missing_notino_public_observation_time")
        else:
            try:
                parsed_observation = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
                if parsed_observation.tzinfo is None:
                    errors.append("notino_public_observation_time_missing_timezone")
                elif parsed_observation > datetime.now(timezone.utc) + timedelta(minutes=5):
                    errors.append("notino_public_observation_time_in_future")
            except ValueError:
                errors.append("invalid_notino_public_observation_time")
        if offer.get("source") != "notino_public_storefront":
            errors.append("unexpected_notino_source")
        from app.connectors.base import ConnectorValidation
        return ConnectorValidation(valid=not errors, errors=tuple(errors))
