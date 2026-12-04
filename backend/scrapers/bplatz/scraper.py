from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

STORE = "Bplatz"
BASE_URL = "https://bplatz.de"
TIMEOUT = (2.5, 6.0)
MAX_CANDIDATES = 40
MAX_CATALOG_PAGES = 12

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
}

STOPWORDS = {"eau", "de", "parfum", "perfume", "edp", "edt", "extrait", "spray", "for", "by", "pour", "ml", "cl", "men", "man", "women", "woman", "unisex", "herren", "damen"}


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def norm(value):
    text = clean(value).lower()
    text = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokens(value):
    return [t for t in norm(value).split() if t not in STOPWORDS and len(t) > 1]


def matches(text, query):
    q = tokens(query)
    if not q:
        return False
    hay = set(norm(text).split())
    if all(token in hay for token in q):
        return True
    compact_query = "".join(q)
    compact_text = "".join(tokens(text))
    return bool(compact_query and compact_query in compact_text)


def size_ml(*values):
    text = " ".join(clean(v) for v in values)
    m = re.search(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(ml|cl|dl|l)\b", text, re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    if unit == "cl": n *= 10
    elif unit == "dl": n *= 100
    elif unit == "l": n *= 1000
    return int(n) if n.is_integer() else n


def parse_price(value):
    if value is None or value == "":
        return None
    text = clean(value).replace("€", "").replace("EUR", "").strip()
    m = re.search(r"\d{1,3}(?:[.,]\d{3})*,\d{2}|\d+(?:[.,]\d{1,2})?", text)
    if not m:
        return None
    raw = m.group(0)
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    else:
        raw = raw.replace(",", ".")
    try:
        n = float(raw)
    except ValueError:
        return None
    return round(n, 2) if 0 < n < 10000 else None


def concentration(*values):
    text = norm(" ".join(clean(v) for v in values))
    if "extrait de parfum" in text or re.search(r"\bextrait\b", text):
        return "Extrait de Parfum"
    if "eau de toilette" in text or re.search(r"\bedt\b", text):
        return "Eau de Toilette"
    if "eau de parfum" in text or re.search(r"\bedp\b", text):
        return "Eau de Parfum"
    if re.search(r"\bparfum\b", text):
        return "Parfum"
    return None


def availability_from_text(text):
    n = norm(text)
    # Negative stock signals must be checked first: "unavailable" contains
    # the substring "available", so checking positive signals first can turn
    # an explicit sold-out page into a false in-stock offer.
    if any(x in n for x in (
        "sold out", "ausverkauft", "out of stock", "unavailable",
        "nicht verfugbar", "nicht vorratig",
    )):
        return "out_of_stock"
    if any(x in n for x in (
        "add to cart", "in den warenkorb", "auf lager", "in stock",
        "available",
    )):
        return "in_stock"
    return "unknown"


def request_json(session, url, params=None):
    try:
        response = session.get(url, params=params, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
    except requests.Timeout as exc:
        raise RuntimeError(f"timeout: {url}") from exc
    except requests.RequestException as exc:
        raise RuntimeError(f"unavailable: {url}: {type(exc).__name__}: {exc}") from exc

    if response.status_code >= 400:
        status = "blocked" if response.status_code in (401, 403, 429) else "unavailable" if response.status_code >= 500 else "error"
        response.close()
        raise RuntimeError(f"{status}: HTTP {response.status_code}: {url}")

    try:
        return response.json()
    except (ValueError, TypeError) as exc:
        raise RuntimeError(f"error: invalid JSON: {url}") from exc
    finally:
        response.close()


def add_candidate(url, query, candidates, seen):
    if not url:
        return
    absolute = urljoin(BASE_URL, str(url)).split("#", 1)[0].rstrip("/")
    if "/products/" not in absolute.lower():
        return
    if not matches(absolute, query):
        return
    if absolute in seen:
        return
    seen.add(absolute)
    candidates.append(absolute)


def _discover_products_json(session, query, candidates, seen):
    """Generic Shopify catalog fallback.

    This is store catalog discovery only: it does not know any perfume name
    or variant. The final product page remains authoritative for price/stock.
    """
    for page in range(1, MAX_CATALOG_PAGES + 1):
        data = request_json(
            session,
            BASE_URL + "/products.json",
            {"limit": 250, "page": page},
        )
        if not isinstance(data, dict):
            return
        products = data.get("products")
        if not isinstance(products, list) or not products:
            return

        for product in products:
            if not isinstance(product, dict):
                continue
            title = clean(product.get("title"))
            vendor = clean(product.get("vendor"))
            handle = clean(product.get("handle"))
            url = product.get("url") or ("/products/" + handle if handle else "")
            if matches(f"{title} {vendor} {handle} {url}", query):
                # Shopify product JSON exposes the authoritative variant IDs.
                # Discover each purchasable variant URL separately so the
                # normal product-page fetch/parser remains the source of price,
                # currency and stock. Do not also enqueue the parent URL when
                # explicit variant IDs are available: that could duplicate the
                # default variant under a second StoreProduct identity.
                variants = product.get("variants")
                variant_ids = []
                if isinstance(variants, list):
                    for variant in variants:
                        if not isinstance(variant, dict):
                            continue
                        variant_id = str(variant.get("id") or "").strip()
                        if variant_id.isdigit() and variant_id not in variant_ids:
                            variant_ids.append(variant_id)

                if variant_ids:
                    product_url = urljoin(BASE_URL, str(url)).split("#", 1)[0]
                    separator = "&" if "?" in product_url else "?"
                    for variant_id in variant_ids:
                        add_candidate(
                            f"{product_url}{separator}variant={variant_id}",
                            query, candidates, seen,
                        )
                        if len(candidates) >= MAX_CANDIDATES:
                            return
                else:
                    add_candidate(url, query, candidates, seen)
                    if len(candidates) >= MAX_CANDIDATES:
                        return

        if len(products) < 250:
            return


def _discover_from_sitemap(session, query, candidates, seen):
    """Generic Shopify sitemap fallback, including nested sitemap indexes."""
    pending = [BASE_URL + "/sitemap.xml"]
    visited = set()

    while pending and len(visited) < 20 and len(candidates) < MAX_CANDIDATES:
        sitemap_url = pending.pop(0)
        if sitemap_url in visited:
            continue
        visited.add(sitemap_url)

        try:
            response = session.get(
                sitemap_url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True
            )
            if response.status_code >= 400:
                response.close()
                continue
            text = response.text or ""
            response.close()
        except requests.RequestException:
            continue

        for raw_url in re.findall(r"<loc>\s*([^<]+)\s*</loc>", text, re.I):
            url = urljoin(BASE_URL, clean(raw_url)).split("#", 1)[0]
            low = url.lower()
            if low.endswith(".xml") or "sitemap" in low:
                if url not in visited:
                    pending.append(url)
                continue
            add_candidate(url, query, candidates, seen)
            if len(candidates) >= MAX_CANDIDATES:
                return


def discover(session, query):
    """Generic multi-channel discovery; one channel failure never aborts fallbacks."""
    candidates, seen, errors = [], set(), []
    discovery_verified = False

    def record(source, exc):
        text = str(exc)
        status = next(
            (x for x in ("timeout", "blocked", "unavailable", "error")
             if text.startswith(x + ":")),
            "error",
        )
        errors.append({"source": source, "status": status, "error": text})

    for params in (
        {"q": query, "resources[type]": "product", "resources[limit]": 50,
         "resources[options][unavailable_products]": "show"},
        {"q": query, "resources[type]": "product", "resources[limit]": 50},
    ):
        try:
            data = request_json(session, BASE_URL + "/search/suggest.json", params)
            discovery_verified = True
            products = (((data or {}).get("resources") or {}).get("results") or {}).get("products") or []
            for product in products:
                if not isinstance(product, dict):
                    continue
                title = product.get("title") or ""
                vendor = product.get("vendor") or ""
                url = product.get("url") or product.get("product_url")
                if matches(f"{title} {vendor}", query):
                    add_candidate(url, query, candidates, seen)
        except Exception as exc:
            record("shopify_predictive_search", exc)

    try:
        data = request_json(session, BASE_URL + "/search.json",
                            {"q": query, "type": "product", "limit": 50})
        discovery_verified = True
        for product in (data or {}).get("products") or []:
            if not isinstance(product, dict):
                continue
            url = product.get("url") or product.get("handle")
            if url and not str(url).startswith("/") and product.get("handle"):
                url = "/products/" + str(product["handle"])
            elif url and not str(url).startswith("/products/") and product.get("handle"):
                url = "/products/" + str(product["handle"])
            if matches(f"{product.get('title','')} {product.get('vendor','')} {url or ''}", query):
                add_candidate(url, query, candidates, seen)
    except Exception as exc:
        record("shopify_search_json", exc)

    try:
        _discover_products_json(session, query, candidates, seen)
        discovery_verified = True
    except Exception as exc:
        record("shopify_products_json", exc)

    try:
        _discover_from_sitemap(session, query, candidates, seen)
        discovery_verified = True
    except Exception as exc:
        record("shopify_sitemap", exc)

    try:
        response = session.get(
            BASE_URL + "/search",
            params={"q": query, "type": "product"},
            headers=HEADERS, timeout=TIMEOUT,
        )
        if response.status_code >= 400:
            status = ("blocked" if response.status_code in (401, 403, 429)
                      else "unavailable" if response.status_code >= 500 else "error")
            raise RuntimeError(f"{status}: HTTP {response.status_code}: {BASE_URL}/search")
        discovery_verified = True
        soup = BeautifulSoup(response.text, "html.parser")
        for anchor in soup.select('a[href*="/products/"]'):
            text = clean(f"{anchor.get('title','')} {anchor.get_text(' ', strip=True)} {anchor.get('href','')}")
            if matches(text, query):
                add_candidate(anchor.get("href"), query, candidates, seen)
        response.close()
    except Exception as exc:
        try:
            response.close()
        except Exception:
            pass
        record("html_search", exc)

    return candidates[:MAX_CANDIDATES], errors, discovery_verified

def jsonld_product(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        queue = data if isinstance(data, list) else [data]
        while queue:
            item = queue.pop(0)
            if isinstance(item, list):
                queue.extend(item)
            elif isinstance(item, dict):
                typ = item.get("@type")
                types = typ if isinstance(typ, list) else [typ]
                if any(str(t).lower() in {"product", "productgroup"} for t in types):
                    return item
                graph = item.get("@graph")
                if isinstance(graph, list):
                    queue.extend(graph)
    return {}


def offer_list(product):
    offers = product.get("offers") if isinstance(product, dict) else None
    if isinstance(offers, dict):
        return [offers]
    if isinstance(offers, list):
        return [x for x in offers if isinstance(x, dict)]
    return []


def selected_shopify_variant(soup, final_url):
    """Return only Shopify evidence tied to the variant ID in this product URL."""
    requested_ids = parse_qs(urlparse(str(final_url or "")).query).get("variant", [])
    if not requested_ids:
        return None
    if len(requested_ids) != 1 or not str(requested_ids[0]).isdigit():
        return None
    requested_id = str(requested_ids[0])

    currency = None
    selected = None
    for script in soup.find_all("script"):
        script_text = script.string or script.get_text(" ", strip=False)
        if not script_text:
            continue

        currency_match = re.search(
            r"ShopifyAnalytics\.meta\.currency\s*=\s*['\"]([A-Z]{3})['\"]",
            script_text,
        )
        if currency_match:
            currency = currency_match.group(1)

        # Shopify's Viewed Product event describes the variant actually
        # selected for this ?variant= URL, including price and stock.
        for match in re.finditer(
            r"\.track\(\s*['\"]Viewed Product['\"]\s*,\s*(\{.*?\})\s*,\s*undefined",
            script_text,
            re.S,
        ):
            try:
                event = json.loads(match.group(1))
            except (TypeError, ValueError):
                continue
            if str(event.get("variantId") or "") == requested_id:
                selected = {
                    "id": requested_id,
                    "price": event.get("price"),
                    "currency": event.get("currency") or currency,
                    "sku": event.get("sku"),
                    "available": event.get("available"),
                    "title": event.get("variant") or event.get("title"),
                    "source": "shopify_viewed_product_event",
                }
                break
        if selected is not None:
            break

    if selected is not None and selected.get("price") not in (None, ""):
        return selected

    # Fallback to Shopify's serialized product variant matrix. Prices in
    # this analytics object are integer minor units (e.g. 2750 = EUR 27.50).
    for script in soup.find_all("script"):
        script_text = script.string or script.get_text(" ", strip=False)
        if not script_text:
            continue
        match = re.search(
            r"\bvar\s+meta\s*=\s*(\{.*?\})\s*;\s*for\s*\(var attr in meta\)",
            script_text,
            re.S,
        )
        if not match:
            continue
        try:
            meta = json.loads(match.group(1))
        except (TypeError, ValueError):
            continue
        product = meta.get("product") if isinstance(meta, dict) else None
        variants = product.get("variants") if isinstance(product, dict) else None
        if not isinstance(variants, list):
            continue
        for variant in variants:
            if not isinstance(variant, dict) or str(variant.get("id") or "") != requested_id:
                continue
            return {
                "id": requested_id,
                "price": variant.get("price"),
                "price_is_minor_units": True,
                "currency": currency,
                "sku": variant.get("sku"),
                "available": variant.get("available"),
                "title": variant.get("public_title") or variant.get("title"),
                "source": "shopify_product_variant_matrix",
            }
    return selected


def parse_product_html(html, final_url, query):
    """Parse one already-fetched Bplatz product page without network access.

    SKU and GTIN are copied only from the structured Product JSON-LD. Missing
    identifiers remain None; they are never inferred from one another.
    """
    soup = BeautifulSoup(html, "html.parser")
    data = jsonld_product(soup)
    h1 = soup.find("h1")
    name = clean((data or {}).get("name") or (h1.get_text(" ", strip=True) if h1 else ""))
    brand_value = data.get("brand")
    brand = clean(brand_value.get("name")) if isinstance(brand_value, dict) else clean(brand_value)
    if not name or not matches(f"{name} {brand}", query):
        return None

    sku_value = data.get("sku")
    gtin_value = next(
        (data.get(key) for key in ("gtin13", "gtin12", "gtin14", "gtin8", "gtin")
         if data.get(key) not in (None, "")),
        None,
    )
    sku = clean(sku_value) if sku_value not in (None, "") else None
    gtin = clean(gtin_value) if gtin_value not in (None, "") else None

    selected_variant = selected_shopify_variant(soup, final_url)
    requested_variant_ids = parse_qs(urlparse(str(final_url or "")).query).get("variant", [])
    if requested_variant_ids and (
        selected_variant is None
        or str(selected_variant.get("id") or "") != str(requested_variant_ids[0])
        or selected_variant.get("price") in (None, "")
    ):
        # Never attach the first/default product offer to a different variant URL.
        return None

    variant_title = str((selected_variant or {}).get("title") or "")
    size = size_ml(variant_title, name) if variant_title else None
    if size is None:
        size = size_ml(name, soup.get_text(" ", strip=True))
    offers = offer_list(data)
    explicit_currency = next(
        (clean(offer.get("priceCurrency")) for offer in offers
         if offer.get("priceCurrency") not in (None, "")),
        None,
    )
    price = None
    availability = None
    for offer in offers:
        p = parse_price(offer.get("price") or offer.get("lowPrice"))
        if p is not None:
            price = p
            break
    for offer in offers:
        a = norm(offer.get("availability") or "")
        if "outofstock" in a or "soldout" in a:
            availability = "out_of_stock"
        elif "instock" in a or "available" in a:
            availability = "in_stock"

    if selected_variant is not None:
        selected_price = selected_variant.get("price")
        if selected_variant.get("price_is_minor_units"):
            try:
                selected_price = float(selected_price) / 100
            except (TypeError, ValueError):
                selected_price = None
        selected_price = parse_price(selected_price)
        if selected_price is None:
            return None
        price = selected_price
        selected_currency = clean(selected_variant.get("currency"))
        if selected_currency:
            explicit_currency = selected_currency
        selected_sku = clean(selected_variant.get("sku"))
        if selected_sku:
            if sku != selected_sku:
                # Product-level GTIN cannot safely identify a sibling variant.
                gtin = None
            sku = selected_sku
        selected_availability = selected_variant.get("available")
        if isinstance(selected_availability, bool):
            availability = "in_stock" if selected_availability else "out_of_stock"

    page_text = soup.get_text(" ", strip=True)
    if availability is None:
        availability = availability_from_text(page_text)

    if price is None:
        price_patterns = [
            r"retail\\s+price\\s*€\\s*([0-9]+(?:[.,][0-9]{1,2})?)",
            r"price\\s*€\\s*([0-9]+(?:[.,][0-9]{1,2})?)",
            r"€\\s*([0-9]+(?:[.,][0-9]{1,2})?)",
        ]
        for pattern in price_patterns:
            m = re.search(pattern, page_text, re.I)
            if m:
                price = parse_price(m.group(1))
                if price is not None:
                    break

    image = data.get("image")
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url") or image.get("contentUrl")
    if not image:
        meta = soup.select_one('meta[property="og:image"]')
        image = meta.get("content") if meta else None
    if image:
        image = urljoin(BASE_URL, str(image))

    return {
        "store": STORE,
        "source": {"source_name": name, "source_brand": brand or None, "url": final_url, "image": image},
        "identity": {"gtin": gtin, "mpn": None, "sku": sku, "store_product_id": {"value": final_url, "source": "product_url"}, "store_variant_id": ({"value": selected_variant["id"], "source": "shopify_variant_url"} if selected_variant else None)},
        "attributes": {"size_ml": {"value": size, "source": "product_page"} if size is not None else None, "concentration": {"value": concentration(name), "source": "product_title"} if concentration(name) else None, "gender": {"value": "unknown", "source": "not_explicit"}, "packaging_type": {"value": "product", "source": "default"}},
        "offer": {"price": price, "currency": explicit_currency or "EUR", "currency_explicit": bool(explicit_currency), "availability": availability},
        "provenance": {"source_page": final_url, "product_source": "shopify_product_page"},
        "raw_data": {"jsonld": data, "selected_shopify_variant": selected_variant},
        "name": name,
        "brand": brand,
        "sku": sku,
        "gtin": gtin,
        "price": f"{price:.2f} €" if price is not None else None,
        "price_num": price,
        "currency": explicit_currency or "EUR",
        "currency_explicit": bool(explicit_currency),
        "url": final_url,
        "available": True if availability == "in_stock" else False if availability == "out_of_stock" else None,
        "availability": availability,
        "size_ml": size,
        "size": f"{int(size)} ml" if size is not None and float(size).is_integer() else (f"{size} ml" if size is not None else None),
        "concentration": concentration(name),
        "image": image,
    }



def extract_product_page(session, url, query, html=None):
    """Expose Bplatz's authoritative parser to catalog hydration.

    Reuse the already-fetched HTML when supplied. The page's own H1 is used
    as the parser query because hydration is already bound to this exact URL;
    this avoids treating URL slug wording as product identity.
    """
    final_url = url
    if html is None:
        try:
            response = session.get(
                url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True,
            )
            if response.status_code >= 400:
                response.close()
                return None
            html = response.text
            final_url = response.url or url
            response.close()
        except requests.RequestException:
            return None
    soup = BeautifulSoup(html, "html.parser")
    product = jsonld_product(soup)
    h1 = soup.find("h1")
    page_title = clean((product or {}).get("name") or (h1.get_text(" ", strip=True) if h1 else ""))
    if not page_title:
        return None
    return parse_product_html(html, final_url, page_title)


def product_from_page(session, url, query):
    try:
        response = session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        if response.status_code >= 400:
            response.close()
            return None
        html = response.text
        final_url = response.url
        response.close()
    except requests.RequestException:
        return None
    return parse_product_html(html, final_url, query)


def _search_report(query):
    query = clean(query)
    if not query:
        return {"status": "success", "verified": True, "results": [], "error": None, "details": {"verified_empty": True}}

    session = requests.Session()
    results, seen = [], set()
    try:
        try:
            candidates, discovery_errors, discovery_verified = discover(session, query)
        except Exception as exc:
            text = str(exc)
            status = next((x for x in ("timeout", "blocked", "unavailable", "error") if text.startswith(x + ":")), "error")
            return {"status": status, "verified": False, "results": [], "error": text, "details": {"verified_empty": False}}

        for url in candidates:
            try:
                item = product_from_page(session, url, query)
            except Exception:
                item = None
            if not item:
                continue
            key = (item.get("url"), item.get("size_ml"))
            if key in seen:
                continue
            seen.add(key)
            results.append(item)

        results.sort(key=lambda x: (x.get("available") is not True, x.get("price_num") is None, x.get("price_num") or 999999))
        if results:
            return {"status": "partial" if discovery_errors else "success", "verified": True,
                    "results": results, "error": None,
                    "details": {"verified_empty": False, "candidate_count": len(candidates),
                                "discovery_verified": discovery_verified, "discovery_errors": discovery_errors}}
        if discovery_verified:
            return {"status": "success", "verified": True, "results": [], "error": None,
                    "details": {"verified_empty": True, "candidate_count": len(candidates),
                                "discovery_verified": True, "discovery_errors": discovery_errors}}
        first = discovery_errors[0] if discovery_errors else {"status": "unavailable", "error": "discovery_not_verified"}
        return {"status": first["status"], "verified": False, "results": [], "error": first["error"],
                "details": {"verified_empty": False, "candidate_count": len(candidates),
                            "discovery_verified": False, "discovery_errors": discovery_errors}}
    finally:
        session.close()


def search(query):
    return _search_report(query).get("results", [])


def search_stream(query, emit=None):
    report = _search_report(query)
    if callable(emit):
        for row in report.get("results", []):
            emit(row)
    return report


def scrape(query):
    return search(query)
