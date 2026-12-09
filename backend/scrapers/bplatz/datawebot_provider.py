"""Datawebot REST adapter for Bplatz; all calls run in background ingestion only."""
from __future__ import annotations

import os
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

import requests

API = "https://api.datawebot.com/v1"
SEARCH_ENDPOINT = "s_bplatz_de.search_items"
PRODUCT_ENDPOINT = "s_bplatz_de.product_details"
TIMEOUT = (5, 45)
MAX_POLLS = 8


class DatawebotError(RuntimeError):
    def __init__(
        self, message: str, retry_after_seconds: int | None = None,
        http_status: int | None = None,
    ):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.http_status = http_status


def _headers() -> dict[str, str]:
    key = os.environ.get("DATAWEBOT_API_KEY", "").strip()
    if not key:
        raise DatawebotError("unavailable: DATAWEBOT_API_KEY is not configured")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json",
            "Content-Type": "application/json"}


def _request(method: str, path: str, *, body: dict | None = None) -> dict:
    try:
        response = requests.request(
            method, API + path, headers=_headers(), json=body, timeout=TIMEOUT
        )
    except requests.Timeout as exc:
        raise DatawebotError("timeout: Datawebot request timed out") from exc
    except requests.RequestException as exc:
        raise DatawebotError(f"unavailable: Datawebot network error: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        retry = response.headers.get("Retry-After")
        try:
            retry_seconds = max(1, int(float(retry))) if retry else None
        except (TypeError, ValueError):
            retry_seconds = None
        code = "blocked" if response.status_code in (401, 403) else (
            "unavailable" if response.status_code in (429, 500, 502, 503, 504) else "error"
        )
        try:
            detail = response.json().get("error", {}).get("message") or response.text[:300]
        except (ValueError, AttributeError):
            detail = response.text[:300]
        response.close()
        raise DatawebotError(
            f"{code}: Datawebot HTTP {response.status_code}: {detail}",
            retry_seconds, response.status_code,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise DatawebotError("unavailable: Datawebot returned invalid JSON") from exc
    finally:
        response.close()
    if not isinstance(payload, dict):
        raise DatawebotError("unavailable: Datawebot returned a non-object response")
    return payload


def _finish(payload: dict, *, allow_no_results: bool = False) -> dict:
    status = str(payload.get("status") or "").lower()
    request_id = payload.get("request_id") or payload.get("id")
    for _ in range(MAX_POLLS):
        if status not in {"working", "pending", "initiated", "running"}:
            break
        if not request_id:
            raise DatawebotError("unavailable: Datawebot working response has no request_id")
        delay = payload.get("check_after_seconds") or payload.get("poll_after_seconds") or 5
        try:
            delay = min(20, max(2, int(delay)))
        except (TypeError, ValueError):
            delay = 5
        time.sleep(delay)
        payload = _request("GET", f"/requests/{request_id}")
        status = str(payload.get("status") or "").lower()
    if status in {"working", "pending", "initiated", "running"}:
        raise DatawebotError("unavailable: Datawebot request exceeded the bounded polling window")
    if status in {"failed", "unavailable", "error"}:
        error = payload.get("error") or payload.get("message") or status
        error_code = error.get("code") if isinstance(error, dict) else None
        # Datawebot reports a valid empty search as a failed request with
        # code=no_results. It is not an API outage and must not quarantine
        # the retailer. Restrict this interpretation to search endpoints;
        # a missing product-details response remains an extraction failure.
        if allow_no_results and error_code == "no_results":
            return {**payload, "status": "done", "products": []}
        raise DatawebotError(f"unavailable: Datawebot job {status}: {error}")
    return payload


def _submit(endpoint: str, url: str) -> dict:
    body = {
        "capability": "endpoint" if endpoint != PRODUCT_ENDPOINT else "product",
        **({"endpoint": endpoint} if endpoint != PRODUCT_ENDPOINT else {}),
        "url": url,
        "format": "structured",
    }
    if endpoint != PRODUCT_ENDPOINT:
        body["max_pages"] = 1
    return _finish(_request("POST", "/requests", body=body), allow_no_results=endpoint == SEARCH_ENDPOINT)


def _stock(value) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if any(token in text for token in ("out_of_stock", "outofstock", "sold_out", "soldout", "unavailable", "ausverkauft")):
        return "out_of_stock"
    if any(token in text for token in ("in_stock", "instock", "available", "lieferbar")):
        return "in_stock"
    return "unknown"


def _amount(price):
    if isinstance(price, dict):
        price = price.get("amount")
    try:
        value = Decimal(str(price))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return float(value) if value.is_finite() and value > 0 else None


def _identifiers(details: dict) -> tuple[str | None, str | None]:
    gtin = sku = None
    for item in details.get("identifiers") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").lower()
        value = str(item.get("value") or "").strip()
        if not value:
            continue
        if kind in {"gtin", "gtin13", "gtin12", "gtin14", "gtin8"} and gtin is None:
            gtin = value
        elif kind in {"source_sku", "sku"} and sku is None:
            sku = value
    return gtin, sku


def _raw(product: dict) -> dict:
    details = product.get("details") if isinstance(product.get("details"), dict) else {}
    price = product.get("price") if isinstance(product.get("price"), dict) else {}
    name = str(product.get("title") or "").strip()
    url = str(product.get("url") or "").strip()
    brand = str(details.get("brand") or "").strip()
    amount = _amount(price)
    currency = str(price.get("currency") or "").strip().upper() or None
    availability = _stock(product.get("availability"))
    gtin, sku = _identifiers(details)
    variants = details.get("variants") if isinstance(details.get("variants"), list) else []
    # Do not guess which size/price to publish when the source exposes multiple variants.
    if len(variants) > 1:
        # The catalog identity currently represents one retailer variant per
        # StoreProduct. Until the provider exposes a stable variant selector,
        # never publish a parent-level price for a multi-variant product.
        amount = None
    size_match = __import__("re").search(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(ml|cl)\b", name, __import__("re").I)
    size = None
    if size_match:
        size = float(size_match.group(1).replace(",", ".")) * (10 if size_match.group(2).lower() == "cl" else 1)
    from scrapers.bplatz.scraper import concentration
    concentration_value = concentration(name)
    raw = {
        "store": "Bplatz",
        "source": {"source_name": name, "source_brand": brand or None, "url": url,
                   "image": product.get("image_url")},
        "identity": {"gtin": gtin, "sku": sku,
                     "store_product_id": {"value": url, "source": "datawebot_product_url"},
                     "store_variant_id": None},
        "attributes": {
            "size_ml": {"value": size, "source": "product_title"} if size is not None else None,
            "concentration": {"value": concentration_value, "source": "product_title"} if concentration_value else None,
        },
        "offer": {"price": amount, "currency": currency,
                  "currency_explicit": bool(currency), "availability": availability},
        "raw_data": {"datawebot": product},
        "name": name, "brand": brand or None, "gtin": gtin, "sku": sku,
        "price_num": amount, "currency": currency,
        "currency_explicit": bool(currency), "availability": availability,
        "available": True if availability == "in_stock" else False if availability == "out_of_stock" else None,
        "size_ml": size, "concentration": concentration_value,
        "url": url, "image": product.get("image_url"),
    }
    return raw


def search(query: str) -> dict:
    url = "https://bplatz.de/search?" + urlencode({"q": query, "type": "product"})
    payload = _submit(SEARCH_ENDPOINT, url)
    products = payload.get("products") or []
    if not isinstance(products, list):
        raise DatawebotError("unavailable: Datawebot search response has no products array")
    rows = []
    for product in products:
        if not isinstance(product, dict):
            continue
        link = str(product.get("url") or "").strip()
        from scrapers.bplatz.scraper import is_allowed_bplatz_url
        from urllib.parse import urlsplit
        parsed = urlsplit(link)
        if not is_allowed_bplatz_url(link) or not parsed.path.lower().startswith("/products/"):
            continue
        rows.append({
            "name": product.get("title"),
            "brand": None,
            "url": link,
            "source": {"source_name": product.get("title"), "url": link, "image": product.get("image_url")},
            "offer": {"price": _amount(product.get("price")), "currency": (
                (product.get("price") or {}).get("currency") if isinstance(product.get("price"), dict) else None
            ), "availability": _stock(product.get("availability"))},
            "raw_data": {"datawebot_search": product},
        })
    return {"status": "success", "verified": True, "results": rows, "error": None,
            "details": {"verified_empty": not rows, "provider": "datawebot",
                        "candidate_count": len(rows), "as_of": (payload.get("meta") or {}).get("as_of")}}


def fetch_product(url: str) -> dict | None:
    from scrapers.bplatz.scraper import is_allowed_bplatz_url
    from urllib.parse import urlsplit
    parsed = urlsplit(str(url or ""))
    if not is_allowed_bplatz_url(url) or not parsed.path.lower().startswith("/products/"):
        raise ValueError("Bplatz Datawebot fetch requires a canonical product URL")
    payload = _submit(PRODUCT_ENDPOINT, url)
    product = payload.get("product")
    if not isinstance(product, dict):
        raise DatawebotError("unavailable: Datawebot product response has no product object")
    raw = _raw(product)
    if not raw.get("name") or raw.get("url") != url:
        raise DatawebotError("unavailable: Datawebot product identity does not match requested URL")
    return raw
