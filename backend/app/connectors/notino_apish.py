"""Independent API.SH-backed Notino connector for isolated Catalog-First validation.

This adapter is deliberately NOT registered in the production runtime. It uses
API.SH as a third-party provider, never CJ/VIV, and never writes to PostgreSQL.
Discovery is query-seeded and carries API.SH's provider page cursor through the
shared dispatcher. Runtime activation still requires separate configuration
and acceptance. Use only operator-approved query seeds.
"""
from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import requests

from app.connectors.base import (
    ConnectorUnavailable, DiscoveryPage, DiscoveredProduct, StoreConnector,
)
from app.catalog.normalization import extract_concentration

BASE_URL = "https://api.api.sh/notino/v1"
# Markets explicitly documented as supported by API.SH for this integration.
COUNTRIES = {"fr", "be", "de", "it", "nl"}
PAGE_SIZE = 24
PRODUCT_ID_RE = re.compile(r"/p-(\d+)(?:/|$)", re.I)

_RESTRICTED_CONTENT_KEYS = {"description", "descriptions", "review", "reviews", "reviewtext", "reviewtexts"}


def _is_restricted_content_key(key: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
    return (
        normalized in _RESTRICTED_CONTENT_KEYS
        or "image" in normalized
        or normalized.startswith(("thumbnail", "picture", "gallery", "photo"))
    )


def _without_restricted_content(value: Any) -> Any:
    """Return provider facts while excluding image, description and review content."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if _is_restricted_content_key(key):
                continue
            cleaned[str(key)] = _without_restricted_content(item)
        return cleaned
    if isinstance(value, list):
        return [_without_restricted_content(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_without_restricted_content(item) for item in value)
    return value



def _positive_decimal(value: Any) -> Decimal | None:
    if isinstance(value, Mapping):
        value = value.get("value")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _size_ml(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.search(r"([0-9]+(?:[.,][0-9]+)?)\s*(ml|cl|l|oz)", value, re.I)
    if not match:
        return None
    try:
        amount = Decimal(match.group(1).replace(",", "."))
    except InvalidOperation:
        return None
    unit = match.group(2).lower()
    if unit == "cl":
        amount *= 10
    elif unit == "l":
        amount *= 1000
    elif unit == "oz":
        amount *= Decimal("29.5735")
    if amount <= 0 or amount != amount.to_integral_value():
        return None
    return int(amount)


def _availability(value: Any) -> str | None:
    if value is True:
        return "in_stock"
    if value is False:
        return "out_of_stock"
    if isinstance(value, str):
        value = value.strip().lower()
        if value in {"canbebought", "instock", "in_stock", "available"}:
            return "in_stock"
        if value in {"notsellable", "outofstock", "out_of_stock", "unavailable"}:
            return "out_of_stock"
    return None


def _safe_product_url(value: Any, country: str) -> str | None:
    if not isinstance(value, str):
        return None
    parsed = urlparse(value.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    allowed_hosts = {
        f"notino.{country}",
        f"www.notino.{country}",
    }
    if country == "uk":
        allowed_hosts.update({"notino.co.uk", "www.notino.co.uk"})
    if parsed.hostname.lower() not in allowed_hosts:
        return None
    if not PRODUCT_ID_RE.search(parsed.path):
        return None
    return value.strip()


class NotinoApiShConnector(StoreConnector):
    """API.SH Notino adapter; all network I/O runs outside the event loop."""

    store_key = "notino"

    def __init__(
        self,
        *,
        country: str = "fr",
        api_key: str | None = None,
        discovery_query: str | None = None,
        timeout_seconds: int = 30,
        session: Any | None = None,
    ) -> None:
        self.country = str(country).strip().lower()
        if self.country not in COUNTRIES:
            raise ValueError("unsupported Notino/API.SH country")
        self.api_key = (api_key if api_key is not None else os.environ.get("APISH_API_KEY", "")).strip()
        self.discovery_query = str(
            discovery_query
            or os.environ.get(f"SCENTHUNTER_NOTINO_APISH_QUERY_{self.country.upper()}", "")
            or "parfum"
        ).strip()
        if not self.api_key:
            raise ValueError("APISH_API_KEY is required; connector remains disabled without it")
        if not self.discovery_query:
            raise ValueError("an operator-approved Notino API.SH discovery query is required")
        if timeout_seconds < 1 or timeout_seconds > 120:
            raise ValueError("timeout_seconds must be between 1 and 120")
        super().__init__()
        self.timeout_seconds = timeout_seconds
        self._session = session or requests.Session()
        self._headers = {"x-api-key": self.api_key, "Accept": "application/json"}

    def _get(self, endpoint: str, params: Mapping[str, Any]) -> dict[str, Any]:
        try:
            # Always bypass API.SH's 24-hour response cache for price/stock
            # ingestion. fetched_at then records the provider's live source fetch.
            request_params = dict(params)
            request_params["fresh"] = 1
            response = self._session.get(
                f"{BASE_URL}/{endpoint}", params=request_params,
                headers=self._headers, timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise ConnectorUnavailable(f"API.SH Notino {endpoint} request failed: {type(exc).__name__}") from exc
        except (ValueError, TypeError) as exc:
            raise ConnectorUnavailable(f"API.SH Notino {endpoint} returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise ConnectorUnavailable(f"API.SH Notino {endpoint} returned an invalid response")
        return payload

    @staticmethod
    def _item_variants(item: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
        variants = item.get("variants")
        if isinstance(variants, list) and variants:
            return tuple(v for v in variants if isinstance(v, Mapping))
        item_id = str(item.get("id") or "").strip()
        return ({"id": item_id, "size": item.get("annotation"), "url": item.get("url")},) if item_id else ()

    async def discover_page(
        self, *, cursor: str | None = None, limit: int = PAGE_SIZE
    ) -> DiscoveryPage:
        if limit != PAGE_SIZE:
            raise ValueError(f"API.SH discovery page size must be {PAGE_SIZE}")
        try:
            page = int(cursor or "1")
        except (TypeError, ValueError):
            raise ValueError("cursor must be a positive API page number") from None
        if page < 1:
            raise ValueError("cursor must be a positive API page number")
        payload = await asyncio.to_thread(
            self._get, "search",
            {"q": self.discovery_query, "country": self.country, "sort": "price_asc", "page": page},
        )
        items = payload.get("items")
        if not isinstance(items, list):
            raise ConnectorUnavailable("API.SH Notino search response is missing items")
        discovered: dict[str, DiscoveredProduct] = {}
        for item in items:
            if not isinstance(item, Mapping):
                continue
            parent_url = _safe_product_url(item.get("url"), self.country)
            for variant in self._item_variants(item):
                external_id = str(variant.get("id") or "").strip()
                if not external_id.isdigit():
                    continue
                product_url = _safe_product_url(variant.get("url"), self.country) or parent_url
                if not product_url:
                    continue
                discovered.setdefault(external_id, DiscoveredProduct(
                    external_product_id=external_id,
                    product_url=product_url,
                    raw_payload={
                        "provider": "api_sh_notino",
                        "country": self.country,
                        "parent_product_id": str(item.get("id") or ""),
                        "search_item": _without_restricted_content(item),
                        "variant_hint": _without_restricted_content(variant),
                        "credits_used": payload.get("credits_used"),
                        "fetched_at": payload.get("fetched_at"),
                    },
                ))
        provider_next = payload.get("next_page")
        if provider_next in (None, False, "", 0):
            next_cursor = None
        elif provider_next is True:
            next_cursor = str(page + 1)
        elif isinstance(provider_next, (int, str)) and str(provider_next).isdigit():
            next_cursor = str(provider_next)
            if int(next_cursor) <= page:
                raise ConnectorUnavailable("API.SH Notino search returned a non-advancing next_page cursor")
        else:
            raise ConnectorUnavailable("API.SH Notino search returned an invalid next_page cursor")
        return DiscoveryPage(
            items=tuple(discovered.values()),
            next_cursor=next_cursor,
            has_more=next_cursor is not None,
        )

    async def discover_products(
        self, *, cursor: str | None = None, limit: int = PAGE_SIZE
    ) -> Sequence[DiscoveredProduct]:
        page = await self.discover_page(cursor=cursor, limit=limit)
        return tuple(page.items)

    def _variant_record(self, detail: Mapping[str, Any], external_id: str) -> dict[str, Any] | None:
        variants = detail.get("variants")
        if not isinstance(variants, list):
            variants = []
        variant = next(
            (v for v in variants if isinstance(v, Mapping) and str(v.get("id") or "") == external_id),
            None,
        )
        if variant is None and str(detail.get("id") or "") == external_id:
            variant = {
                "id": external_id, "url": detail.get("url"), "size": detail.get("annotation"),
                "price": detail.get("price"), "in_stock": detail.get("in_stock"),
                "ean": detail.get("ean"), "product_code": detail.get("product_code"),
            }
        if variant is None:
            return None
        url = _safe_product_url(variant.get("url") or detail.get("url"), self.country)
        price = _positive_decimal(variant.get("price") or detail.get("price"))
        price_obj = variant.get("price") or detail.get("price")
        currency = str(price_obj.get("currency") or "").upper() if isinstance(price_obj, Mapping) else ""
        stock = variant.get("in_stock")
        if stock is None:
            stock = detail.get("in_stock")
        availability = _availability(stock if stock is not None else variant.get("availability"))
        if not url:
            return None
        return {
            "external_product_id": external_id,
            "title": str(detail.get("name") or ""),
            "brand": str(detail.get("brand") or ""),
            "annotation": str(detail.get("annotation") or ""),
            "size": str(variant.get("size") or ""),
            "size_ml": _size_ml(variant.get("size") or detail.get("annotation")),
            "concentration": extract_concentration(
                str(detail.get("annotation") or ""), market=self.country.upper()
            ) or None,
            "market": self.country.upper(),
            "price": str(price) if price is not None else None,
            "currency": currency,
            "currency_explicit": bool(currency),
            "availability": availability or "unknown",
            "product_url": url,
            "url": url,
            "gtin": variant.get("ean") or variant.get("gtin"),
            "sku": variant.get("product_code") or detail.get("product_code"),
            "image_url": None,
            "is_perfume": detail.get("is_perfume"),
            "source": "api_sh_notino",
            "source_updated_at": None,
            "provider_fetched_at": detail.get("fetched_at"),
            "provider_cached": detail.get("cached"),
            "provider_credits_used": detail.get("credits_used"),
            "raw_payload": _without_restricted_content(detail),
        }

    async def fetch_product(self, external_product_id: str) -> Mapping[str, Any] | None:
        identifier = str(external_product_id or "").strip()
        if not identifier.isdigit():
            return None
        detail = await asyncio.to_thread(
            self._get, "product", {"id": identifier, "country": self.country}
        )
        if detail.get("is_perfume") is not True:
            return None
        return self._variant_record(detail, identifier)

    async def fetch_offers(self, product_key: str) -> Sequence[Mapping[str, Any]]:
        record = await self.fetch_product(product_key)
        return (record,) if record else ()

    async def fetch_price_and_stock(self, offer_id: str) -> Mapping[str, Any]:
        record = await self.fetch_product(offer_id)
        if record is None:
            raise LookupError("Notino API.SH product variant not found")
        return {
            key: record.get(key) for key in (
                "external_product_id", "product_url", "url", "price", "currency",
                "currency_explicit", "availability", "source_updated_at",
                "provider_fetched_at", "provider_cached", "provider_credits_used",
                "source", "raw_payload",
            )
        }

    def parse_raw(self, raw: Mapping[str, Any]) -> Mapping[str, Any]:
        return {
            "raw_name": raw.get("title"),
            "brand_raw": raw.get("brand"),
            "size_ml": raw.get("size_ml"),
            "concentration": raw.get("concentration"),
            "market": raw.get("market") or self.country.upper(),
            "price": raw.get("price"),
            "currency": raw.get("currency"),
            "currency_explicit": raw.get("currency_explicit") is True,
            "availability": raw.get("availability"),
            "product_url": raw.get("product_url"),
            "url": raw.get("url"),
            "external_product_id": raw.get("external_product_id"),
            "gtin": raw.get("gtin"),
            "sku": raw.get("sku"),
            "image_url": None,
            "source": "api_sh_notino",
            "source_updated_at": raw.get("source_updated_at"),
            "raw_payload": {
                "provider": "api_sh_notino",
                "provider_fetched_at": raw.get("provider_fetched_at"),
                "provider_cached": raw.get("provider_cached"),
                "provider_credits_used": raw.get("provider_credits_used"),
                "payload": raw.get("raw_payload"),
            },
        }

    def validate_offer(self, offer: Mapping[str, Any]):
        base_validation = super().validate_offer(offer)
        errors = list(base_validation.errors)
        if offer.get("currency") != "EUR":
            errors.append("notino_market_currency_not_eur")
        if offer.get("availability") not in {"in_stock", "out_of_stock"}:
            errors.append("availability_not_explicit")
        if offer.get("currency_explicit") is not True:
            errors.append("currency_not_explicit")
        from app.connectors.base import ConnectorValidation
        return ConnectorValidation(valid=not errors, errors=tuple(dict.fromkeys(errors)))
