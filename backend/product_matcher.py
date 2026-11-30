"""ScentHunter central product identity matcher.

This module is the single identity layer between RAW scraper output and the
frontend.  Scrapers expose source data; this module resolves that data to a
canonical catalog/family identity without store-specific or product-specific
exceptions.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from functools import lru_cache
from collections import Counter
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def _matcher_diagnostics_enabled() -> bool:
    """Enable per-offer matcher logs only when explicitly requested."""
    return os.environ.get("SCENTHUNTER_MATCHER_DIAGNOSTICS", "").strip().lower() in {"1", "true", "yes", "on"}


def normalize(value: Any) -> str:
    value = str(value or "").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def catalog_norm(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("’", "").replace("'", "")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_concentration(value: Any) -> str:
    """Return a canonical concentration token without losing variant identity."""
    text = catalog_norm(value)
    if not text:
        return ""

    patterns = (
        ("eau de parfum intense", "edp_intense"),
        ("intense eau de parfum", "edp_intense"),
        ("eau de toilette intense", "edt_intense"),
        ("intense eau de toilette", "edt_intense"),
        ("edp intense", "edp_intense"),
        ("intense edp", "edp_intense"),
        ("edt intense", "edt_intense"),
        ("intense edt", "edt_intense"),
        ("parfum intense", "parfum_intense"),
        ("intense parfum", "parfum_intense"),
        ("eau de parfum", "edp"),
        ("eau de toilette", "edt"),
        ("eau de cologne", "edc"),
        ("eau fraiche", "eau_fraiche"),
        ("extrait de parfum", "extrait"),
        ("edp", "edp"),
        ("edt", "edt"),
        ("edc", "edc"),
        ("parfum", "parfum"),
        ("elixir", "elixir"),
    )
    for phrase, token in patterns:
        if re.search(rf"\b{re.escape(phrase)}\b", text, flags=re.I):
            return token
    return ""


def catalog_clean_text(value: Any) -> str:
    """Remove only commercial descriptors, never gender/variant markers."""
    text = catalog_norm(value)

    text = re.sub(
        r"\b\d+(?:[.,]\d+)?\s*(?:ml|cl)\b",
        " ",
        text,
        flags=re.I,
    )

    text = re.sub(
        r"\b(?:eau\s+de\s+parfum|eau\s+de\s+toilette|"
        r"eau\s+de\s+cologne|eau\s+fraiche|"
        r"extrait\s+de\s+parfum|edp|edt|edc|parfum|perfume|spray)\b",
        " ",
        text,
        flags=re.I,
    )

    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=32768)
def _catalog_variant_key_cached(value: str) -> str:
    return catalog_clean_text(value)


def catalog_variant_key(value: Any) -> str:
    # Registry aliases and offer identity strings are normalized repeatedly
    # during one broad search. Cache the pure normalization by its string form.
    return _catalog_variant_key_cached(str(value or ""))


@lru_cache(maxsize=8192)
def _audience_for_normalized_key(value: str) -> Optional[str]:
    patterns = {
        "donna": r"\b(?:donna|women|woman|her|femme|dames|damen)\b",
        "uomo": r"\b(?:uomo|men|man|him|homme|herren|heren)\b",
    }
    found = [
        audience for audience, pattern in patterns.items()
        if re.search(pattern, value, flags=re.I)
    ]
    return found[0] if len(found) == 1 else None


@lru_cache(maxsize=512)
def _normalized_family_excluded_keys(
    excluded_products: Tuple[str, ...],
    excluded_aliases: Tuple[str, ...],
) -> frozenset[str]:
    return frozenset(
        catalog_variant_key(value)
        for value in (*excluded_products, *excluded_aliases)
    )


def stable_auto_id(brand: Any, name: Any) -> str:
    key = f"{normalize(brand)}::{normalize(name)}"
    return "SH-AUTO-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def stable_family_id(family_id: Any, canonical_name: Any) -> str:
    key = f"{normalize(family_id)}::{normalize(canonical_name)}"
    return "SH-FAMILY-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def extract_size_ml(text: str) -> Optional[int]:
    if not text:
        return None

    text = normalize(text)
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(ml|millilitri|litri|l|oz|fl\.?\s*oz)",
        text,
        re.I,
    )
    if not match:
        return None

    value = float(match.group(1))
    unit = match.group(2).lower()

    if unit in ("l", "litri"):
        return int(value * 1000)
    if unit in ("oz", "fl. oz", "fl oz"):
        return int(value * 29.5735)
    return int(value)


def first_value(item: Dict[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _nested_source(item: Dict[str, Any]) -> Dict[str, Any]:
    value = item.get("source")
    return value if isinstance(value, dict) else {}


def _nested_identity(item: Dict[str, Any]) -> Dict[str, Any]:
    value = item.get("identity")
    return value if isinstance(value, dict) else {}


def _nested_attributes(item: Dict[str, Any]) -> Dict[str, Any]:
    value = item.get("attributes")
    return value if isinstance(value, dict) else {}


def _nested_attribute_value(item: Dict[str, Any], key: str) -> Any:
    value = _nested_attributes(item).get(key)
    return value.get("value") if isinstance(value, dict) else value


def identifier(item: Dict[str, Any], keys: Sequence[str]) -> str:
    value = first_value(item, keys)
    if not value:
        value = first_value(_nested_identity(item), keys)
    return normalize(value).replace(" ", "") if value else ""


def size_ml(item: Dict[str, Any]) -> Optional[float]:
    explicit = item.get("size_ml")
    if explicit in (None, ""):
        explicit = _nested_attribute_value(item, "size_ml")

    if explicit not in (None, ""):
        try:
            return float(str(explicit).replace(",", "."))
        except (TypeError, ValueError):
            pass

    text = " ".join(
        str(item.get(k) or "")
        for k in ("name", "title", "product_name", "canonical_name", "size", "format")
    )
    source = _nested_source(item)
    text += " " + " ".join(
        str(source.get(k) or "") for k in ("source_name", "name", "title")
    )

    match = re.search(
        r"\b(\d{1,4}(?:[.,]\d+)?)\s*(ml|cl)\b",
        text,
        re.I,
    )
    if not match:
        return None

    value = float(match.group(1).replace(",", "."))
    if match.group(2).lower() == "cl":
        value *= 10
    return value


@dataclass(frozen=True)
class CatalogProduct:
    catalog_id: str
    brand: str
    name: str
    aliases: Tuple[str, ...] = ()
    formats_ml: Tuple[float, ...] = ()
    gtins: Tuple[str, ...] = ()
    mpns: Tuple[str, ...] = ()
    family_id: str = ""
    family_name: str = ""
    catalog_variant: str = ""
    concentration: str = ""
    canonical_image: Optional[str] = None

    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        variant_aliases: Sequence[str] = (),
        variant_sizes: Sequence[float] = (),
    ) -> "CatalogProduct":
        catalog_id = str(
            data.get("product_id")
            or data.get("id")
            or data.get("catalog_id")
            or ""
        ).strip()
        brand = str(
            data.get("brand_name")
            or data.get("brand")
            or ""
        ).strip()
        canonical_name = str(
            data.get("canonical_name")
            or data.get("name")
            or data.get("family_name")
            or ""
        ).strip()
        family_name = str(
            data.get("family_name")
            or canonical_name
            or ""
        ).strip()
        family_id = str(data.get("family_id") or "").strip()

        aliases: List[str] = []
        for value in (
            data.get("aliases") or [],
            variant_aliases,
        ):
            if isinstance(value, str):
                value = [value]
            for alias in value:
                alias = str(alias or "").strip()
                if alias and alias not in aliases:
                    aliases.append(alias)

        # The canonical name is always a valid identity form.
        if canonical_name and canonical_name not in aliases:
            aliases.insert(0, canonical_name)

        formats: List[float] = []
        for value in (
            data.get("formats_ml") or [],
            variant_sizes,
        ):
            if isinstance(value, (str, int, float)):
                value = [value]
            for raw in value:
                try:
                    number = float(raw)
                except (TypeError, ValueError):
                    continue
                if number not in formats:
                    formats.append(number)

        def normalize_ids(values: Any) -> Tuple[str, ...]:
            if isinstance(values, (str, int, float)):
                values = [values]
            return tuple(
                identifier({"v": value}, ("v",))
                for value in (values or [])
                if str(value).strip()
            )

        return cls(
            catalog_id=catalog_id,
            brand=brand,
            name=canonical_name,
            aliases=tuple(aliases),
            formats_ml=tuple(formats),
            gtins=normalize_ids(data.get("gtins") or data.get("ean")),
            mpns=normalize_ids(data.get("mpns") or data.get("mpn")),
            family_id=family_id,
            family_name=family_name,
            catalog_variant=canonical_name,
            concentration=str(data.get("concentration") or "").strip(),
            canonical_image=str(data.get("canonical_image") or "").strip() or None,
        )

    @property
    def normalized_brand(self) -> str:
        return normalize(self.brand)

    @property
    def normalized_name(self) -> str:
        return normalize(self.name)

    @property
    def normalized_aliases(self) -> Tuple[str, ...]:
        return tuple(normalize(x) for x in self.aliases if normalize(x))


class ProductMatcher:
    _URL_CONCENTRATION_TOKENS = frozenset(
        {
            "edp", "edt", "edc", "eau_fraiche",
            "extrait", "parfum", "parfum_intense",
            "edp_intense", "edt_intense",
        }
    )

    GTIN_KEYS = (
        "gtin", "ean", "ean13", "ean_code", "barcode", "upc",
    )
    MPN_KEYS = (
        "mpn", "manufacturer_part_number", "manufacturerNumber",
    )
    CATALOG_KEYS = (
        "catalog_id", "master_id", "item_group_id", "product_id",
    )
    BRAND_KEYS = ("brand", "manufacturer", "maker")
    NAME_KEYS = ("name", "title", "product_name")

    def __init__(
        self,
        catalog: Iterable[Dict[str, Any] | CatalogProduct] | Dict[str, Any],
        family_registry: Optional[Dict[str, Any] | Iterable[Dict[str, Any]]] = None,
    ) -> None:
        self.family_registry = self._normalize_family_registry(family_registry)
        self._family_sibling_cache: Dict[tuple[str, str], tuple[Dict[str, Any], ...]] = {}

        if isinstance(catalog, dict):
            raw_products = catalog.get("products") or []
            raw_variants = catalog.get("variants") or []
        else:
            raw_products = list(catalog or [])
            raw_variants = []

        # Collect variant data by parent product_id.  Normal catalog products
        # receive their variant aliases/sizes exactly as before.
        variants_by_product: Dict[str, Dict[str, Any]] = {}
        for variant in raw_variants:
            if not isinstance(variant, dict):
                continue

            product_id = str(variant.get("product_id") or "").strip()
            if not product_id:
                continue

            bucket = variants_by_product.setdefault(
                product_id,
                {"aliases": [], "sizes": []},
            )

            aliases = variant.get("aliases") or []
            if isinstance(aliases, str):
                aliases = [aliases]

            for alias in aliases:
                alias = str(alias or "").strip()
                if alias and alias not in bucket["aliases"]:
                    bucket["aliases"].append(alias)

            try:
                size = float(variant.get("size_ml"))
                if size not in bucket["sizes"]:
                    bucket["sizes"].append(size)
            except (TypeError, ValueError):
                pass

        # Keep track of real parent products so orphan variants can be
        # materialized without replacing or duplicating normal catalog rows.
        existing_product_ids: set[str] = set()
        for item in raw_products:
            if isinstance(item, CatalogProduct):
                if item.catalog_id:
                    existing_product_ids.add(item.catalog_id)
                continue
            if not isinstance(item, dict):
                continue

            product_id = str(
                item.get("product_id")
                or item.get("id")
                or item.get("catalog_id")
                or ""
            ).strip()
            if product_id:
                existing_product_ids.add(product_id)

        self.catalog: List[CatalogProduct] = []

        # Original catalog products: unchanged loading path.
        for item in raw_products:
            if isinstance(item, CatalogProduct):
                self.catalog.append(item)
                continue
            if not isinstance(item, dict):
                continue

            product_id = str(
                item.get("product_id")
                or item.get("id")
                or item.get("catalog_id")
                or ""
            ).strip()

            bucket = variants_by_product.get(
                product_id,
                {"aliases": [], "sizes": []},
            )

            product = CatalogProduct.from_dict(
                item,
                variant_aliases=bucket["aliases"],
                variant_sizes=bucket["sizes"],
            )

            if product.name:
                self.catalog.append(product)

        # Some catalog.json variants have a product_id but no corresponding
        # parent entry in "products".  Materialize ONLY those orphan variants
        # as synthetic CatalogProduct rows.  This is deliberately limited to
        # variants that can be tied to the family registry, so it cannot turn
        # arbitrary scraper text into a catalog identity.
        for product_id, bucket in variants_by_product.items():
            if product_id in existing_product_ids:
                continue

            aliases: List[str] = list(bucket["aliases"])
            sizes: List[float] = list(bucket["sizes"])

            brand = ""
            family_name = ""
            family_id = ""
            canonical_name = ""

            # Match the orphan variant against the canonical family registry.
            # Use normalized identity text rather than raw string equality so
            # punctuation/diacritics cannot prevent a valid catalog-family link.
            orphan_keys = {
                self._url_catalog_identity_text(value)
                for value in aliases
                if value
            }
            orphan_keys.discard("")

            for family in self.family_registry:
                family_id_candidate = str(
                    family.get("family_id") or ""
                ).strip()
                family_brand = str(
                    family.get("brand") or ""
                ).strip()

                for variant in family.get("variants") or []:
                    variant_canonical = str(
                        variant.get("canonical_name") or ""
                    ).strip()
                    variant_aliases = variant.get("aliases") or []
                    if isinstance(variant_aliases, str):
                        variant_aliases = [variant_aliases]

                    registry_names = [
                        variant_canonical,
                        *(
                            str(value or "").strip()
                            for value in variant_aliases
                        ),
                    ]
                    registry_keys = {
                        self._url_catalog_identity_text(value)
                        for value in registry_names
                        if value
                    }
                    registry_keys.discard("")

                    if orphan_keys & registry_keys:
                        brand = family_brand
                        family_name = variant_canonical
                        family_id = family_id_candidate
                        canonical_name = variant_canonical

                        for value in registry_names:
                            if value and value not in aliases:
                                aliases.append(value)
                        break

                if canonical_name:
                    break

            # Never create a synthetic catalog identity from an unverified
            # orphan variant.  The existing matcher remains authoritative for
            # everything else.
            if not canonical_name:
                continue

            synthetic_product_data: Dict[str, Any] = {
                "product_id": product_id,
                "brand": brand,
                "brand_name": brand,
                "canonical_name": canonical_name,
                "name": canonical_name,
                "family_name": family_name or canonical_name,
                "family_id": family_id,
                "aliases": aliases,
                "formats_ml": sizes,
            }

            product = CatalogProduct.from_dict(
                synthetic_product_data,
                variant_aliases=(),
                variant_sizes=sizes,
            )

            if product.name:
                self.catalog.append(product)

        # Build ALL indexes only after the complete catalog has been assembled.
        # In particular, these must not live inside the orphan-variant loop.
        self._by_gtin: Dict[str, List[CatalogProduct]] = {}
        self._by_mpn: Dict[str, List[CatalogProduct]] = {}
        self._by_catalog_id: Dict[str, CatalogProduct] = {}
        self._by_identity: Dict[Tuple[str, str], CatalogProduct] = {}

        for product in self.catalog:
            if product.catalog_id:
                self._by_catalog_id[normalize(product.catalog_id)] = product

            identity_key = (
                normalize(product.family_id),
                catalog_variant_key(product.name),
            )
            if identity_key[0] and identity_key[1]:
                self._by_identity.setdefault(identity_key, product)

            for value in product.gtins:
                self._by_gtin.setdefault(value, []).append(product)

            for value in product.mpns:
                self._by_mpn.setdefault(value, []).append(product)

        # Precompute immutable URL-identity data once per catalog product.
        # A search can score the same catalog against many offers; rebuilding
        # normalized aliases and concentration metadata for every offer was
        # unnecessarily expensive and could monopolize a store worker.
        self._url_product_cache: Dict[int, Tuple[Tuple[Any, ...], ...]] = {}
        # Token postings let generic URL identity lookup inspect only products
        # that share at least one identity token with the offer URL. This is a
        # lossless candidate-generation optimization: every positive URL score
        # requires at least one shared identity token.
        self._url_token_index: Dict[str, set[int]] = {}
        for product in self.catalog:
            product_cache: List[Tuple[Any, ...]] = []
            catalog_identity_tokens = frozenset(
                self._url_catalog_identity_text(product.name).split()
            )
            product_concentration = self._product_concentration(product)
            for alias in (product.name, *product.aliases):
                candidate = self._url_catalog_identity_text(alias)
                if not candidate:
                    continue
                c_tokens = frozenset(candidate.split())
                identity_candidate = " ".join(
                    token
                    for token in candidate.split()
                    if token not in self._URL_CONCENTRATION_TOKENS
                    or token in catalog_identity_tokens
                )
                identity_c_tokens = frozenset(identity_candidate.split())
                if not identity_c_tokens:
                    continue
                product_cache.append(
                    (
                        alias,
                        c_tokens,
                        identity_candidate,
                        identity_c_tokens,
                        product_concentration,
                    )
                )
            self._url_product_cache[id(product)] = tuple(product_cache)
            url_index_tokens = set()
            for _alias, _c_tokens, _identity_candidate, identity_c_tokens, _concentration in product_cache:
                url_index_tokens.update(identity_c_tokens)
            for token in url_index_tokens:
                self._url_token_index.setdefault(token, set()).add(id(product))

        # Precompute text/brand blocking data once per catalog product.
        # Generic matching must preserve the same identity rules, but it must
        # not normalize and rescan the entire catalog for every retailer offer.
        self._normalized_brand_cache: Dict[int, str] = {}
        self._text_product_cache: Dict[int, Tuple[Tuple[Any, ...], ...]] = {}
        self._text_specificity_cache: Dict[int, int] = {}
        self._brand_compatible_cache: Dict[str, Tuple[CatalogProduct, ...]] = {}
        self._catalog_by_id: Dict[int, CatalogProduct] = {
            id(product): product for product in self.catalog
        }
        self._brand_compatible_by_id_cache: Dict[str, Dict[int, CatalogProduct]] = {}

        # Family-variant lookup postings.  `_catalog_product_for_family_variant`
        # is called for every matched retailer offer.  The legacy fallback used
        # to scan the complete catalog twice for every offer when the fast
        # family-id index missed, which made broad family searches increasingly
        # expensive as the catalog grew.  These postings are lossless: every
        # candidate that could contribute an exact name or alias overlap is
        # placed under each of its normalized identity keys.
        self._family_identity_index: Dict[Tuple[str, str], Tuple[CatalogProduct, ...]] = {}
        self._brand_identity_index: Dict[Tuple[str, str], Tuple[CatalogProduct, ...]] = {}
        family_identity_buckets: Dict[Tuple[str, str], List[CatalogProduct]] = {}
        brand_identity_buckets: Dict[Tuple[str, str], List[CatalogProduct]] = {}
        for product in self.catalog:
            identity_keys = {
                self._url_catalog_identity_text(product.name),
                self._url_catalog_identity_text(product.family_name),
                *(self._url_catalog_identity_text(value) for value in product.aliases),
            }
            identity_keys.discard("")
            family_key = normalize(product.family_id)
            brand_key = catalog_norm(product.brand)
            if family_key:
                for identity_key in identity_keys:
                    family_identity_buckets.setdefault((family_key, identity_key), []).append(product)
            if brand_key:
                for identity_key in identity_keys:
                    brand_identity_buckets.setdefault((brand_key, identity_key), []).append(product)

        self._family_identity_index = {
            key: tuple(value) for key, value in family_identity_buckets.items()
        }
        self._brand_identity_index = {
            key: tuple(value) for key, value in brand_identity_buckets.items()
        }

        # Text postings are a lossless candidate generator for accepted text
        # matches: a positive F-score requires at least one shared token.
        self._text_token_index: Dict[str, set[int]] = {}
        self._text_exact_index: Dict[str, Tuple[CatalogProduct, ...]] = {}

        for product in self.catalog:
            product_id = id(product)
            normalized_brand = normalize(product.brand)
            self._normalized_brand_cache[product_id] = normalized_brand

            text_cache: List[Tuple[Any, ...]] = []
            for candidate in (product.normalized_name, *product.normalized_aliases):
                if not candidate:
                    continue
                cleaned = catalog_clean_text(candidate)
                if not cleaned:
                    continue
                tokens = tuple(cleaned.split())
                if not tokens:
                    continue
                token_set = frozenset(tokens)
                text_cache.append((cleaned, tokens, token_set))

            self._text_product_cache[product_id] = tuple(text_cache)
            for cleaned, _tokens, token_set in text_cache:
                for token in token_set:
                    self._text_token_index.setdefault(token, set()).add(product_id)
                exact_bucket = list(self._text_exact_index.get(cleaned, ()))
                if product not in exact_bucket:
                    exact_bucket.append(product)
                self._text_exact_index[cleaned] = tuple(exact_bucket)
            self._text_specificity_cache[product_id] = len(
                set(self._variant_specificity_key(product.name, product.brand).split())
            )

    @staticmethod
    def _normalize_family_registry(
        registry: Optional[Dict[str, Any] | Iterable[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        if isinstance(registry, dict):
            families = registry.get("families") or []
        else:
            families = list(registry or [])

        output: List[Dict[str, Any]] = []
        for family in families:
            if not isinstance(family, dict):
                continue

            family_id = str(family.get("family_id") or "").strip()
            brand = str(family.get("brand") or "").strip()
            query_aliases = family.get("query_aliases") or family.get("search_aliases") or []
            if isinstance(query_aliases, str):
                query_aliases = [query_aliases]

            raw_products = family.get("products") or family.get("allowed_variants") or family.get("variants") or []
            variants: List[Dict[str, Any]] = []
            for variant in raw_products:
                if not isinstance(variant, dict):
                    continue
                canonical = str(
                    variant.get("canonical_name") or variant.get("name") or ""
                ).strip()
                if not canonical:
                    continue
                aliases = variant.get("aliases") or []
                if isinstance(aliases, str):
                    aliases = [aliases]
                valid_aliases: List[str] = []
                for value in [canonical, *aliases]:
                    value = str(value or "").strip()
                    if value and value not in valid_aliases:
                        valid_aliases.append(value)
                normalized_aliases = tuple(
                    ProductMatcher._url_catalog_identity_text(value)
                    for value in valid_aliases
                    if ProductMatcher._url_catalog_identity_text(value)
                )
                alias_token_sequences = tuple(
                    tuple(catalog_variant_key(value).split())
                    for value in valid_aliases
                    if catalog_variant_key(value)
                )
                alias_token_sets = tuple(frozenset(tokens) for tokens in alias_token_sequences)
                url_alias_data = []
                for value in valid_aliases:
                    specificity_key = ProductMatcher._variant_specificity_key(value, brand)
                    if specificity_key:
                        url_alias_data.append((specificity_key, frozenset(specificity_key.split())))
                identity_text = " ".join((canonical, *valid_aliases))
                raw_formats = variant.get("formats_ml") or variant.get("sizes_ml") or ()
                if isinstance(raw_formats, (str, int, float)):
                    raw_formats = [raw_formats]
                normalized_formats = []
                for raw_format in raw_formats:
                    try:
                        size_value = float(raw_format)
                    except (TypeError, ValueError):
                        continue
                    if size_value > 0 and size_value not in normalized_formats:
                        normalized_formats.append(size_value)
                variants.append(
                    {
                        "canonical_name": canonical,
                        "concentration": str(variant.get("concentration") or "").strip(),
                        "formats_ml": tuple(normalized_formats),
                        "is_tester": variant.get("is_tester"),
                        "is_refill": variant.get("is_refill"),
                        "is_gift_set": variant.get("is_gift_set"),
                        "is_mini": variant.get("is_mini"),
                        "is_multi_pack": variant.get("is_multi_pack"),
                        # Preserve curated image metadata from family_registry.
                        # Dropping these fields here made synthetic family cards
                        # lose their verified canonical image downstream.
                        "canonical_image": str(variant.get("canonical_image") or "").strip(),
                        "image": str(variant.get("image") or "").strip(),
                        "aliases": valid_aliases,
                        "normalized_aliases": normalized_aliases,
                        "_normalized_alias_set": frozenset(normalized_aliases),
                        "_alias_token_sequences": alias_token_sequences,
                        "_alias_token_sets": alias_token_sets,
                        "_url_alias_data": tuple(url_alias_data),
                        "_audience": _audience_for_normalized_key(catalog_variant_key(identity_text)),
                        "_canonical_specificity_key": ProductMatcher._variant_specificity_key(canonical, brand),
                        "_specificity_count": len(set(ProductMatcher._variant_specificity_key(canonical, brand).split())),
                    }
                )

            normalized_query_aliases = tuple(
                catalog_variant_key(value)
                for value in query_aliases
                if catalog_variant_key(value)
            )
            family_query_tokens = frozenset(
                token for value in normalized_query_aliases for token in value.split()
            )
            output.append(
                {
                    "family_id": family_id,
                    "brand": brand,
                    "query_aliases": [
                        str(value).strip()
                        for value in query_aliases
                        if str(value or "").strip()
                    ],
                    "normalized_query_aliases": normalized_query_aliases,
                    "_family_query_tokens": family_query_tokens,
                    "variants": variants,
                    "excluded_products": tuple(
                        str(value).strip()
                        for value in (family.get("excluded_products") or [])
                        if str(value or "").strip()
                    ),
                    "excluded_aliases": tuple(
                        str(value).strip()
                        for value in (family.get("excluded_aliases") or [])
                        if str(value or "").strip()
                    ),
                }
            )
        return output

    @staticmethod
    def _offer_brand(offer: Dict[str, Any]) -> str:
        """Return a usable retailer brand, treating placeholders as missing.

        Retailers sometimes expose literal placeholders such as ``?`` when
        the brand is unknown.  That is not a real brand and must not block a
        family-registry identity match.  Normalize it centrally so the identity
        layer remains robust even when an older scraper emits the placeholder.
        """
        def usable(value: Any) -> str:
            value = str(value or "").strip()
            if not value:
                return ""
            if value.lower() in {
                "?", "unknown", "n/a", "na", "none", "null", "-", "—",
            }:
                return ""
            return normalize(value)

        def retailer_brand_placeholder(raw_value: Any) -> bool:
            """Return True when a retailer label was incorrectly exposed as brand.

            Some generic store APIs put their own shop name in the product
            ``brand`` field.  That value is not product identity and must not
            block the catalog matcher.  Compare only against retailer/source
            metadata already present on the offer; no store or perfume names
            are hard-coded here.
            """
            candidate = usable(raw_value)
            if not candidate:
                return False

            source = _nested_source(offer)
            retailer_values = (
                offer.get("store"),
                offer.get("shop"),
                offer.get("retailer"),
                offer.get("retailer_name"),
                offer.get("merchant"),
                offer.get("vendor"),
                offer.get("seller"),
                source.get("store"),
                source.get("shop"),
                source.get("retailer"),
                source.get("retailer_name"),
                source.get("merchant"),
                source.get("vendor"),
                source.get("seller"),
                source.get("source_name"),
            )

            candidate_key = catalog_norm(candidate).replace(" ", "")
            for retailer_value in retailer_values:
                retailer_key = catalog_norm(retailer_value).replace(" ", "")
                if retailer_key and candidate_key == retailer_key:
                    return True
            return False

        value = first_value(offer, ProductMatcher.BRAND_KEYS)
        brand = usable(value)
        if brand and not retailer_brand_placeholder(value):
            return brand

        source = _nested_source(offer)
        value = first_value(source, ("source_brand", "brand", "manufacturer"))
        brand = usable(value)
        if brand and not retailer_brand_placeholder(value):
            return brand
        return ""

    @staticmethod
    def _offer_name(offer: Dict[str, Any]) -> str:
        value = first_value(offer, ProductMatcher.NAME_KEYS)
        if value:
            return normalize(value)
        source = _nested_source(offer)
        value = first_value(source, ("source_name", "name", "title"))
        return normalize(value) if value else ""

    NON_FRAGRANCE_MARKERS = (
        "body mist", "body spray", "hair mist", "hair body mist",
        "hair and body mist", "body hair mist", "body lotion",
        "body cream", "body creme", "body shimmer", "body butter",
        "body milk", "body wash", "shower gel", "shower cream",
        "shower foam", "shower oil", "shampoo", "conditioner",
        "deodorant", "antiperspirant", "after shave", "aftershave",
        "hand cream", "hand lotion", "face cream", "face lotion",
        "face mist", "soap", "cleanser", "cleansing", "face wash",
        "facial wash", "toner", "tonique", "tonico", "tónico",
        "gesichtswasser", "moisturizer", "moisturiser",
        "face and beard", "beard oil", "beard balm", "beard cream", "shower", "bath gel", "bath oil",
        "bagnoschiuma", "gel doccia", "gel douche", "duschgel",
        # Generic non-fragrance packaging/product markers.
        "coffret", "coffrets", "gift set", "giftset", "set regalo",
        "geschenkset", "duftset", "discovery set", "fragrance set",
        "perfume set", "parfum set", "travel set", "bundle",
        "pack", "kit", "duo", "trio", "gift box", "giftbox",
        # Common retailer abbreviations for deodorant / shower products.
        "deo", "deostick", "deo stick", "deodorant stick", "dst", "sg",
        # Generic multilingual after-shave / shaving / cosmetic markers.
        "apres rasage", "apres-rasage", "after shave", "aftershave",
        "shave gel", "shaving gel", "shaving foam", "shaving cream",
        "gel de afeitado", "espuma de afeitar", "crema de afeitar",
        "rasiergel", "rasier-schaum", "rasiercreme", "gel de rasage",
        "mousse a raser", "creme a raser",
        "rasage", "shaving", "barber", "balsam rasage",
        "duschgel", "dusch gel", "dusche", "body gel",
        "body wash", "body cleanser", "hand wash",
        # Common cosmetic/category labels used by European retailers.
        "lotion", "creme", "cream", "gel douche", "gel doccia",
        "pflege", "kosmetik", "cosmetique", "cosmetica",
    )

    @staticmethod
    def _offer_text(offer: Dict[str, Any]) -> str:
        values = [
            offer.get("name"),
            offer.get("title"),
            offer.get("product_name"),
            offer.get("brand"),
            offer.get("url"),
            # Image/CDN URLs are presentation metadata, not product identity.
            # In particular, dimensions such as "375x500" must never be
            # interpreted by the generic multipack detector as "375 x".
            offer.get("image_alt"),
            offer.get("alt"),
        ]
        source = _nested_source(offer)
        values.extend(
            [
                source.get("source_name"),
                source.get("name"),
                source.get("title"),
                source.get("brand"),
                source.get("url"),
                source.get("product_line"),
            ]
        )
        return " ".join(str(value or "") for value in values)

    @classmethod
    def _is_non_fragrance_offer(cls, offer: Dict[str, Any]) -> bool:
        haystack = catalog_norm(cls._offer_text(offer))
        if not haystack:
            return False

        # Generic multi-pack notation (e.g. "2 x", "3x", "x2")
        # is not a single perfume identity.
        if re.search(r"\b\d+\s*x\b|\bx\s*\d+\b", haystack, flags=re.I):
            return True

        if any(
            re.search(rf"\b{re.escape(marker)}\b", haystack, flags=re.I)
            for marker in cls.NON_FRAGRANCE_MARKERS
        ):
            return True

        # Some retailers/CDNs concatenate category words in slugs or image
        # metadata (e.g. "bodylotion", "aftershave", "showergel"). Compare a
        # compact form as a generic fallback; never depend on a perfume name.
        compact_haystack = haystack.replace(" ", "")
        compact_markers = (
            "bodylotion", "bodycream", "bodymist", "bodyspray",
            "deodorant", "aftershave", "showergel", "showercream",
            "handcream", "facelotion", "facecream", "gel douche",
            "gelfdoccia", "duschgel", "giftset", "travelset",
            "geschenkset", "setregalo", "parfumset", "fragranceset",
        )
        return any(marker.replace(" ", "") in compact_haystack for marker in compact_markers)

    @staticmethod
    def _brand_matches(offer_brand: str, family_brand: str) -> bool:
        if not family_brand or not offer_brand:
            return True
        return catalog_norm(offer_brand) == catalog_norm(family_brand)

    @staticmethod
    def _remove_brand(text: str, brand: str) -> str:
        cleaned = catalog_clean_text(text)
        brand_clean = catalog_clean_text(brand)
        if brand_clean:
            cleaned = re.sub(
                rf"\b{re.escape(brand_clean)}\b",
                " ",
                cleaned,
                flags=re.I,
            )
        return re.sub(r"\s+", " ", cleaned).strip()

    def _sibling_family_candidates(
        self, family: Dict[str, Any], query: str
    ) -> tuple[Dict[str, Any], ...]:
        """Cache the same-brand, more-specific families relevant to a query."""
        query_key = catalog_variant_key(query)
        family_key = str(family.get("family_id") or id(family))
        cache_key = (family_key, query_key)
        cached = self._family_sibling_cache.get(cache_key)
        if cached is not None:
            return cached

        query_tokens = query_key.split()
        family_brand = catalog_norm(family.get("brand", ""))
        candidates = []
        for candidate_family in self.family_registry:
            if candidate_family is family:
                continue
            if catalog_norm(candidate_family.get("brand", "")) != family_brand:
                continue
            aliases = candidate_family.get("normalized_query_aliases", ())
            if any(
                len(alias.split()) > len(query_tokens)
                and any(
                    alias_tokens[index:index + len(query_tokens)] == query_tokens
                    for alias_tokens in [alias.split()]
                    for index in range(len(alias.split()) - len(query_tokens) + 1)
                )
                for alias in aliases
            ):
                candidates.append(candidate_family)

        candidates.sort(
            key=lambda candidate_family: max(
                (len(alias.split()) for alias in candidate_family.get("normalized_query_aliases", ())),
                default=0,
            ),
            reverse=True,
        )
        result = tuple(candidates)
        self._family_sibling_cache[cache_key] = result
        return result

    @lru_cache(maxsize=4096)
    def _family_for_query(self, query: str) -> Optional[Dict[str, Any]]:
        query_key = catalog_variant_key(query)
        if not query_key:
            return None

        for family in self.family_registry:
            if query_key in family["normalized_query_aliases"]:
                return family

        padded = f" {query_key} "
        for family in self.family_registry:
            for alias in family["normalized_query_aliases"]:
                if alias and f" {alias} " in padded:
                    return family
        return None

    def _requested_variant(
        self,
        query: str,
        family: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        # An exact family alias is a broad family search, even when a
        # normalized variant alias (for example an audience-neutralized name)
        # collapses to the same key. Keep broad-family publication enabled.
        family_query_key = catalog_variant_key(query)
        if family_query_key in family.get("normalized_query_aliases", ()):
            return None

        query_key = self._remove_brand(query, family.get("brand", ""))
        # Preserve EDP/EDT/Parfum tokens here; otherwise distinct registry
        # variants such as Eros EDP and Eros EDT collapse to the same key.
        query_key = self._url_catalog_identity_text(query_key)
        for variant in family["variants"]:
            if query_key in variant["normalized_aliases"]:
                return variant
        return None

    @staticmethod
    @lru_cache(maxsize=8192)
    def _variant_specificity_key(value: Any, family_brand: Any = "") -> str:
        """Return identity-bearing variant tokens for specificity comparisons.

        Audience/editorial labels such as "for him", "for her", "men" and
        "women" describe merchandising context, not the fragrance variant.
        The family brand is also excluded so a generic family name cannot win
        a specificity tie merely because it contains the brand token.
        """
        text = ProductMatcher._url_catalog_identity_text(value)
        text = re.sub(
            r"\b(?:for\s+(?:him|her)|men|women|man|woman|unisex|"
            r"homme|femme|herren|damen|heren|dames)\b",
            " ",
            text,
            flags=re.I,
        )
        brand_key = catalog_variant_key(family_brand)
        if brand_key:
            brand_tokens = set(brand_key.split())
            text = " ".join(
                token for token in text.split()
                if token not in brand_tokens
            )
        return re.sub(r"\s+", " ", text).strip()

    def _family_variant_for_offer(
        self,
        offer: Dict[str, Any],
        family: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        # match() already applies the authoritative non-fragrance guard
        # before calling this helper; do not run the same text/regex checks twice.
        offer_brand = self._offer_brand(offer)
        brand_conflict = bool(offer_brand) and not self._brand_matches(
            offer_brand, family.get("brand", "")
        )

        raw_name = first_value(offer, self.NAME_KEYS)
        if not raw_name:
            source = _nested_source(offer)
            raw_name = first_value(source, ("source_name", "name", "title"))

        # If the retailer supplies a conflicting brand, treat that field as
        # non-authoritative only when removing it exposes an exact registered
        # family variant. This is generic and avoids allowing arbitrary brand
        # mismatches to override the canonical family registry.
        candidate_source = raw_name
        if brand_conflict:
            candidate_source = self._remove_brand(candidate_source, offer_brand)
        candidate = self._remove_brand(candidate_source, family.get("brand", ""))
        candidate_key = catalog_variant_key(candidate)
        if not candidate_key:
            return None

        # Resolve explicit audience labels before alias/subphrase matching.
        # Without this guard, a generic alias registered under Uomo (for example
        # "Born In Roma Extradose") can match inside an explicit Donna title.
        def audience_of(value: Any) -> Optional[str]:
            return _audience_for_normalized_key(catalog_variant_key(value))

        offer_audience = audience_of(candidate_key)
        eligible_variants = family["variants"]
        if offer_audience:
            audience_variants = []
            for registered_variant in family["variants"]:
                registered_audience = registered_variant.get("_audience")
                # A retailer's explicit audience label must exclude variants
                # registered for the opposite audience, but it must not exclude
                # otherwise valid variants whose registry names are audience-
                # neutral (e.g. Hawas Ice, Atlantis, Chrome, Viper). Those
                # variants remain eligible for name/URL identity resolution.
                if registered_audience is None or registered_audience == offer_audience:
                    audience_variants.append(registered_variant)
            # If the family explicitly distinguishes audiences, keep the
            # opposite-audience variants out while allowing neutral variants.
            # Reject only when the registry provides no compatible candidate.
            if audience_variants:
                eligible_variants = audience_variants
            else:
                return None

        excluded_products = tuple(str(value or "") for value in (family.get("excluded_products") or ()))
        excluded_aliases = tuple(str(value or "") for value in (family.get("excluded_aliases") or ()))
        excluded = _normalized_family_excluded_keys(excluded_products, excluded_aliases)
        if candidate_key in excluded:
            return None

        exact_family_matches = [
            variant for variant in eligible_variants
            if candidate_key in variant.get("_normalized_alias_set", variant["normalized_aliases"])
        ]
        # The family registry also keeps token aliases for retailer titles with
        # editorial words. That tokenizer can collapse punctuation differently
        # from the exact URL identity normalizer (e.g. L'Homme / L Homme).
        # Reject a token-exact collision across distinct variants before any
        # first-match phrase heuristic can choose by registry order.
        candidate_token_sequence = tuple(candidate_key.split())
        exact_token_variants = [
            variant for variant in eligible_variants
            if candidate_token_sequence in variant.get("_alias_token_sequences", ())
        ]
        if len(exact_token_variants) > 1:
            return None

        # A unique exact registered alias is definitive family identity. Avoid
        # the expensive fuzzy-token and URL fallback scans for this common case.
        if len(exact_family_matches) == 1:
            name_variant: Optional[Dict[str, Any]] = exact_family_matches[0]
            # Preserve the exact-title fast path unless the URL explicitly
            # contains a different registered multi-token variant alias.
            # This keeps common family searches fast while still detecting
            # stale retailer titles that conflict with their destination slug.
            url_texts = self._offer_url_identity_texts(offer)
            if not url_texts:
                if not self._identity_evidence_compatible(
                    offer, name_variant.get("canonical_name", ""),
                    name_variant.get("concentration", ""),
                    name_variant.get("formats_ml") or name_variant.get("sizes_ml") or (),
                    {
                        key: name_variant.get(key)
                        for key in ("is_tester", "is_refill", "is_gift_set", "is_mini", "is_multi_pack")
                    },
                ):
                    return None
                return name_variant

            conflicting_url_variant = False
            brand_key = catalog_norm(family.get("brand", ""))
            name_variant_forms = [
                name_variant.get("canonical_name", ""),
                *name_variant.get("aliases", ()),
            ]
            # Build this once per offer, not once per candidate alias in the
            # nested URL-conflict loop. _url_identity_text is already cached.
            name_variant_token_sets = [
                set(self._url_catalog_identity_text(value).split())
                for value in name_variant_forms
                if self._url_catalog_identity_text(value)
            ]
            for raw_url in url_texts:
                url_parts = [part for part in raw_url.split("/") if part]
                for raw_url_part in ([url_parts[-1]] if url_parts else []) + [raw_url]:
                    url_key = self._url_identity_text(raw_url_part)
                    if brand_key:
                        url_key = re.sub(
                            rf"\b{re.escape(brand_key)}\b", " ", url_key, flags=re.I
                        )
                        url_key = re.sub(r"\s+", " ", url_key).strip()
                    ordered_url_tokens = url_key.split()
                    for candidate_variant in eligible_variants:
                        if candidate_variant.get("canonical_name") == name_variant.get("canonical_name"):
                            continue
                        for alias in candidate_variant.get("aliases", ()):
                            alias_tokens = self._url_catalog_identity_text(alias).split()
                            if len(alias_tokens) < 2:
                                continue
                            # A broad alias shared by a more specific registered
                            # variant is not evidence of a URL/name conflict.
                            # Example: the URL for "Liquid Brun Limited Edition"
                            # necessarily contains "Liquid Brun", but that must
                            # not make the 150 ml Limited Edition conflict with
                            # the generic 100 ml variant. Only a URL alias that
                            # adds identity tokens beyond the exact name variant
                            # can override an exact title match.
                            if any(
                                set(alias_tokens).issubset(form_tokens)
                                for form_tokens in name_variant_token_sets
                            ):
                                continue
                            width = len(alias_tokens)
                            if any(
                                ordered_url_tokens[start:start + width] == alias_tokens
                                for start in range(len(ordered_url_tokens) - width + 1)
                            ):
                                conflicting_url_variant = True
                                break
                        if conflicting_url_variant:
                            break
                    if conflicting_url_variant:
                        break
                if conflicting_url_variant:
                    break

            if not conflicting_url_variant:
                if not self._identity_evidence_compatible(
                    offer, name_variant.get("canonical_name", ""),
                    name_variant.get("concentration", ""),
                    name_variant.get("formats_ml") or name_variant.get("sizes_ml") or (),
                ):
                    return None
                return name_variant
        elif len(exact_family_matches) > 1:
            # The registry normalizer intentionally folds punctuation and
            # diacritics for lookup. If that makes multiple registered variants
            # identical, do not let later token/subset heuristics pick the first
            # entry in registry order.
            return None
        else:
            name_variant = None

        # A conflicting brand may be ignored only when removing that brand
        # exposed an exact registered family alias. Do not let editorial/fuzzy
        # cleanup override a genuine conflicting brand field.
        if brand_conflict and name_variant is None:
            return None

        # Retailers may append or insert audience/editorial labels around the
        # actual variant name. These labels are not part of the variant identity.
        if name_variant is None:
            editorial_tokens = {
                "men", "women", "man", "woman", "heren", "dames",
                "unisex", "unisexe",
                "by", "perfume", "parfum", "fragrance",
            }
            stripped_tokens = [
                token for token in candidate_key.split()
                if token not in editorial_tokens
            ]
            stripped_key = " ".join(stripped_tokens).strip()
            if stripped_key != candidate_key:
                for variant in eligible_variants:
                    if stripped_key in variant.get("_normalized_alias_set", variant["normalized_aliases"]):
                        name_variant = variant
                        break

        # "for men" / "for women" can survive as two tokens after the first
        # pass; remove the complete phrase only when it produces an exact alias.
        if name_variant is None:
            stripped_for_tokens = re.sub(
                r"\bfor\s+(?:men|women|him|her)\b",
                " ",
                stripped_key if name_variant is None else candidate_key,
                flags=re.I,
            )
            stripped_for_tokens = re.sub(r"\s+", " ", stripped_for_tokens).strip()
            if stripped_for_tokens != candidate_key:
                for variant in eligible_variants:
                    if stripped_for_tokens in variant.get("_normalized_alias_set", variant["normalized_aliases"]):
                        name_variant = variant
                        break

        # A retailer may place the family/brand label around the real variant
        # instead of using the canonical ordering, e.g. ``Sun Kissed Aromatix X
        # French Avenue``. Within a closed family, an exact token phrase from a
        # registered variant is sufficient identity evidence. This is still
        # token-based (never substring-based), and therefore ``Kiss`` cannot
        # match ``Kissed``. Single-token variants are allowed here at length 3+
        # because the family scope has already constrained the candidate set.
        if name_variant is None:
            candidate_tokens = candidate_key.split()
            for variant in eligible_variants:
                for alias_tokens in variant.get("_alias_token_sequences", ()):
                    if not alias_tokens:
                        continue
                    if len(alias_tokens) == 1 and len(alias_tokens[0]) < 3:
                        continue
                    width = len(alias_tokens)
                    for start in range(len(candidate_tokens) - width + 1):
                        if candidate_tokens[start:start + width] == list(alias_tokens):
                            name_variant = variant
                            break
                    if name_variant is not None:
                        break
                if name_variant is not None:
                    break

        # A retailer may omit the family prefix from a variant name. Within a
        # closed family, a candidate can therefore be a distinctive subset of
        # one registered alias. Accept it only when the candidate tokens identify
        # exactly one variant in the family. This is generic family-scoped
        # evidence, not a retailer/product exception.
        if name_variant is None:
            family_query_tokens = family.get("_family_query_tokens")
            if family_query_tokens is None:
                family_query_tokens = {
                    token
                    for query_alias in family.get("query_aliases", ())
                    for token in catalog_variant_key(query_alias).split()
                }

            candidate_tokens = [
                token for token in candidate_key.split()
                if len(token) >= 3
                and token not in family_query_tokens
                and token not in {
                    "for", "him", "her", "men", "women", "man", "woman",
                    "unisex", "unisexe", "homme", "femme", "herren", "damen",
                    "heren", "dames", "by", "perfume", "parfum", "fragrance",
                }
            ]
            if candidate_tokens:
                subset_matches = []
                for variant in eligible_variants:
                    alias_token_sets = variant.get("_alias_token_sets", ())
                    if alias_token_sets and any(
                        all(token in alias_tokens for token in candidate_tokens)
                        for alias_tokens in alias_token_sets
                    ):
                        subset_matches.append(variant)

                if len(subset_matches) == 1:
                    name_variant = subset_matches[0]

        # The retailer name can be generic while the URL still contains the
        # actual variant. Resolve URL evidence generically against the family
        # registry aliases. No retailer-specific or perfume-specific rule is used.
        url_best: Optional[Dict[str, Any]] = None
        url_best_score = 0.0
        url_best_specificity = -1

        for raw_url in self._offer_url_identity_texts(offer):
            # Prefer the final URL slug, but also retain the full path as a
            # fallback because some retailers place identity terms in folders.
            url_parts = [part for part in raw_url.split("/") if part]
            url_candidates = []
            if url_parts:
                url_candidates.append(url_parts[-1])
            url_candidates.append(raw_url)

            seen_url_keys = set()
            for raw_url_part in url_candidates:
                url_key = self._url_identity_text(raw_url_part)
                if not url_key or url_key in seen_url_keys:
                    continue
                seen_url_keys.add(url_key)

                # ``_remove_brand`` intentionally strips commercial
                # concentration descriptors for catalog/query normalization.
                # URL family matching cannot use that helper because EDP/EDT/
                # Parfum may be part of the variant identity itself. Remove
                # only the family brand while preserving the URL identity tokens.
                brand_key = catalog_norm(family.get("brand", ""))
                if brand_key:
                    url_key = re.sub(
                        rf"\b{re.escape(brand_key)}\b",
                        " ",
                        url_key,
                        flags=re.I,
                    )
                    url_key = re.sub(r"\s+", " ", url_key).strip()
                url_tokens = set(url_key.split())
                if not url_tokens:
                    continue

                # Retailer URL slugs frequently append non-identity commerce
                # tokens such as size, spray and copy markers. Keep the raw
                # token set for strict identity matching, but also evaluate a
                # noise-reduced set so an exact variant is not penalized by
                # ``...-100-ml-copy`` style URL suffixes.
                url_identity_tokens = {
                    token
                    for token in url_tokens
                    if token not in {
                        "ml", "cl", "spray", "copy", "refill",
                        "limited", "edition",
                        "for", "him", "her", "men", "women",
                        "man", "woman", "unisex", "homme", "femme",
                        "herren", "damen", "heren", "dames",
                    }
                    and not token.isdigit()
                }
                if not url_identity_tokens:
                    url_identity_tokens = url_tokens

                # A full registered variant phrase in the destination slug is
                # stronger identity evidence than a low token-F1 score diluted by
                # concentration and commerce words (for example, "Hawas Malibu"
                # in a URL ending "...eau-de-parfum-100-ml.html"). Keep this
                # phrase check multi-token so a generic family word alone cannot
                # redirect an offer to an arbitrary variant.
                ordered_url_tokens = url_key.split()
                for variant in eligible_variants:
                    best_variant_score = 0.0

                    for alias in variant.get("aliases", ()):
                        alias_ordered_tokens = self._url_catalog_identity_text(alias).split()
                        if len(alias_ordered_tokens) < 2:
                            continue
                        width = len(alias_ordered_tokens)
                        if any(
                            ordered_url_tokens[start:start + width] == alias_ordered_tokens
                            for start in range(len(ordered_url_tokens) - width + 1)
                        ):
                            best_variant_score = 1.0
                            break

                    for alias_key, alias_tokens in variant.get("_url_alias_data", ()):
                        if not alias_key or not alias_tokens:
                            continue

                        # Score both the raw URL and the noise-reduced URL.
                        # The latter handles normal retailer URL suffixes without
                        # introducing any retailer-specific rule.
                        best_alias_score = 0.0
                        for candidate_url_tokens in (url_tokens, url_identity_tokens):
                            intersection = len(alias_tokens & candidate_url_tokens)
                            if not intersection:
                                continue

                            recall = intersection / len(alias_tokens)
                            precision = intersection / len(candidate_url_tokens)
                            f_score = (
                                2 * recall * precision / (recall + precision)
                                if recall + precision
                                else 0.0
                            )
                            best_alias_score = max(best_alias_score, f_score)

                        if not best_alias_score:
                            continue

                        # Token F1 deliberately rewards the most specific alias
                        # present in the slug. A short family name must not receive
                        # an artificial boost merely because it is a contiguous
                        # substring of a longer variant URL.
                        best_variant_score = max(best_variant_score, best_alias_score)

                    if best_variant_score < 0.72:
                        continue

                    specificity = int(variant.get("_specificity_count") or 0)

                    if (
                        best_variant_score > url_best_score
                        or (
                            abs(best_variant_score - url_best_score) < 0.03
                            and specificity > url_best_specificity
                        )
                    ):
                        url_best = variant
                        url_best_score = best_variant_score
                        url_best_specificity = specificity

        if url_best is not None:
            # URL evidence may refine a generic name, but must not downgrade a
            # name that is already more specific. Compare identity-token
            # specificity rather than raw confidence.
            name_specificity = -1
            name_url_score = 0.0
            if name_variant is not None:
                name_key = self._variant_specificity_key(
                    name_variant.get("canonical_name", ""),
                    family.get("brand", ""),
                )
                name_specificity = len(set(name_key.split()))

                # Measure how well the URL actually supports the variant
                # selected from the display name. This lets strong URL evidence
                # replace a contaminated retailer title without hard-coding a
                # retailer or product.
                for raw_url in self._offer_url_identity_texts(offer):
                    url_parts = [part for part in raw_url.split("/") if part]
                    for raw_url_part in ([url_parts[-1]] if url_parts else []) + [raw_url]:
                        url_key = self._url_identity_text(raw_url_part)
                        if not url_key:
                            continue
                        brand_key = catalog_norm(family.get("brand", ""))
                        if brand_key:
                            url_key = re.sub(
                                rf"\b{re.escape(brand_key)}\b", " ", url_key, flags=re.I
                            )
                            url_key = re.sub(r"\s+", " ", url_key).strip()
                        raw_tokens = set(url_key.split())
                        identity_tokens = {
                            token for token in raw_tokens
                            if token not in {"ml", "cl", "spray", "copy", "refill"}
                            and not token.isdigit()
                        } or raw_tokens
                        for alias in name_variant.get("aliases", ()):
                            alias_tokens = set(self._url_catalog_identity_text(alias).split())
                            if not alias_tokens:
                                continue
                            for candidate_tokens in (raw_tokens, identity_tokens):
                                inter = len(alias_tokens & candidate_tokens)
                                if not inter:
                                    continue
                                rec = inter / len(alias_tokens)
                                prec = inter / len(candidate_tokens)
                                if rec + prec:
                                    name_url_score = max(name_url_score, 2 * rec * prec / (rec + prec))

            # A retailer can expose a generic/wrong display name while the
            # canonical product URL contains the exact variant.  When URL
            # evidence is very strong, it must be allowed to override an
            # equally-specific name variant; otherwise cases such as
            # a generic family name paired with a more specific URL remain contaminated.
            # This is generic family-level logic: no retailer or product is
            # hard-coded here.
            # URL audience tokens are intentionally ignored by
            # ``_variant_specificity_key()``. Therefore a URL such as
            # ``...hawas-women...`` cannot distinguish ``Hawas for Her``
            # from ``Hawas for Him``: both reduce to the same identity key
            # (``hawas``). In that situation URL evidence is non-discriminative
            # and must not override an exact/normalized variant resolved from
            # the product name. Otherwise the first equally-scored family
            # variant can win arbitrarily and a requested ``for Her`` offer can
            # be rejected as ``for Him`` later by ``_match_family()``.
            url_is_nondiscriminative = False
            if name_variant is not None and url_best is not None:
                name_identity_key = self._variant_specificity_key(
                    name_variant.get("canonical_name", ""),
                    family.get("brand", ""),
                )
                url_identity_key = self._variant_specificity_key(
                    url_best.get("canonical_name", ""),
                    family.get("brand", ""),
                )
                if (
                    name_variant.get("canonical_name") != url_best.get("canonical_name")
                    and name_identity_key
                    and name_identity_key == url_identity_key
                ):
                    url_is_nondiscriminative = True

            if url_is_nondiscriminative:
                if name_variant is not None and not self._identity_evidence_compatible(
                    offer, name_variant.get("canonical_name", ""),
                    name_variant.get("concentration", ""),
                    name_variant.get("formats_ml") or name_variant.get("sizes_ml") or (),
                ):
                    return None
                return name_variant

            if name_variant is None or (
                url_best_score >= 0.72
                and url_best_score - name_url_score >= 0.20
            ) or (
                url_best_score >= 0.90
                and url_best_specificity >= name_specificity
            ) or (
                url_best_specificity > name_specificity
                and url_best_score >= 0.72
            ):
                if url_best is not None and not self._identity_evidence_compatible(
                    offer, url_best.get("canonical_name", ""),
                    url_best.get("concentration", ""),
                    url_best.get("formats_ml") or url_best.get("sizes_ml") or (),
                    {
                        key: url_best.get(key)
                        for key in ("is_tester", "is_refill", "is_gift_set", "is_mini", "is_multi_pack")
                    },
                ):
                    return None
                return url_best

        if name_variant is not None and not self._identity_evidence_compatible(
            offer, name_variant.get("canonical_name", ""),
            name_variant.get("concentration", ""),
            name_variant.get("formats_ml") or name_variant.get("sizes_ml") or (),
            {
                key: name_variant.get(key)
                for key in ("is_tester", "is_refill", "is_gift_set", "is_mini", "is_multi_pack")
            },
        ):
            return None
        return name_variant

    def _catalog_product_for_family_variant(
        self,
        family: Dict[str, Any],
        variant: Dict[str, Any],
    ) -> Optional[CatalogProduct]:
        family_id = normalize(family.get("family_id", ""))
        # Family-variant lookup must preserve concentration tokens.
        # `catalog_variant_key()` intentionally strips EDP/EDT/Parfum because
        # it is used for broad catalog normalization; using it here collapses
        # identities such as `Eros`, `Eros Eau de Parfum` and `Eros Parfum`.
        canonical_key = self._url_catalog_identity_text(variant.get("canonical_name", ""))

        product = self._by_identity.get((family_id, canonical_key))
        if product is not None:
            return product

        # Legacy catalog rows can store the family/variant name in
        # ``family_name`` or aliases while ``canonical_name`` is only the
        # shorter collection name. The
        # family registry is the canonical variant vocabulary, so resolve the
        # corresponding catalog record by exact canonical/alias identity before
        # falling back to a deterministic family ID.
        best_alias_product: Optional[CatalogProduct] = None
        best_alias_score = 0
        variant_values = [
            str(variant.get("canonical_name") or ""),
            *(str(value or "") for value in (variant.get("aliases") or ())),
        ]
        variant_keys = {self._url_catalog_identity_text(value) for value in variant_values if value}
        variant_keys.discard("")

        # Use the precomputed family postings instead of rescanning the whole
        # catalog.  The union is equivalent to the old full scan because a
        # candidate can only have a positive `variant_keys & candidate_keys`
        # overlap when it is indexed under at least one of those same keys.
        if family_id:
            family_candidates: List[CatalogProduct] = []
            seen_candidates: set[int] = set()
            for variant_key in variant_keys:
                for candidate in self._family_identity_index.get((family_id, variant_key), ()):
                    marker = id(candidate)
                    if marker in seen_candidates:
                        continue
                    seen_candidates.add(marker)
                    family_candidates.append(candidate)

            for candidate in family_candidates:
                if self._url_catalog_identity_text(candidate.name) == canonical_key:
                    return candidate
                candidate_keys = {
                    self._url_catalog_identity_text(candidate.name),
                    self._url_catalog_identity_text(candidate.family_name),
                    *(self._url_catalog_identity_text(value) for value in candidate.aliases),
                }
                candidate_keys.discard("")
                overlap = variant_keys & candidate_keys
                if overlap:
                    score = max(len(key.split()) for key in overlap)
                    if score > best_alias_score:
                        best_alias_product = candidate
                        best_alias_score = score

        if best_alias_product is not None:
            return best_alias_product

        # Some verified legacy catalog rows predate the family_id field.  If an
        # alias exactly identifies the registry variant, it is still safer to
        # reuse that existing catalog identity than to mint a second ID.  Brand
        # matching keeps this generic and prevents cross-brand alias collisions.
        family_brand = catalog_norm(family.get("brand", ""))
        if family_brand:
            brand_candidates: List[CatalogProduct] = []
            seen_candidates: set[int] = set()
            for variant_key in variant_keys:
                for candidate in self._brand_identity_index.get((family_brand, variant_key), ()):
                    marker = id(candidate)
                    if marker in seen_candidates:
                        continue
                    seen_candidates.add(marker)
                    brand_candidates.append(candidate)

            for candidate in brand_candidates:
                candidate_keys = {
                    self._url_catalog_identity_text(candidate.name),
                    self._url_catalog_identity_text(candidate.family_name),
                    *(self._url_catalog_identity_text(value) for value in candidate.aliases),
                }
                candidate_keys.discard("")
                overlap = variant_keys & candidate_keys
                if not overlap:
                    continue
                # Prefer an exact multi-token identity over a generic family token.
                score = max(len(key.split()) for key in overlap)
                if score > best_alias_score:
                    best_alias_product = candidate
                    best_alias_score = score

        return best_alias_product

    def _build_family_result(
        self,
        offer: Dict[str, Any],
        family: Dict[str, Any],
        variant: Dict[str, Any],
    ) -> Dict[str, Any]:
        catalog_product = self._catalog_product_for_family_variant(family, variant)
        canonical_name = variant["canonical_name"]
        family_id = str(family.get("family_id") or "").strip()

        if catalog_product is not None:
            catalog_id = catalog_product.catalog_id
            canonical_brand = catalog_product.brand or str(family.get("brand") or "").strip()
            family_name = catalog_product.family_name or family.get("query_aliases", [canonical_name])[0]
        else:
            catalog_id = stable_family_id(family_id, canonical_name)
            canonical_brand = str(family.get("brand") or "").strip()
            family_name = str((family.get("query_aliases") or [canonical_name])[0]).strip()

        result = dict(offer)
        result.update(
            {
                "catalog_id": catalog_id,
                "family_id": family_id,
                "family_name": family_name,
                "canonical_name": canonical_name,
                "canonical_brand": canonical_brand,
                "catalog_variant": canonical_name,
                "match_method": "family_registry_alias",
                "match_score": 1.0,
                "product_identity": catalog_id,
            }
        )

        resolved_size = size_ml(offer)
        if resolved_size is None:
            variant_sizes = []
            raw_sizes = variant.get("formats_ml") or variant.get("sizes_ml") or []
            if isinstance(raw_sizes, (str, int, float)):
                raw_sizes = [raw_sizes]
            for raw_size in raw_sizes:
                try:
                    value = float(raw_size)
                except (TypeError, ValueError):
                    continue
                if value not in variant_sizes:
                    variant_sizes.append(value)
            if not variant_sizes and catalog_product is not None:
                variant_sizes = list(catalog_product.formats_ml)
            if len(variant_sizes) == 1:
                resolved_size = variant_sizes[0]

        if resolved_size is not None:
            result["size_ml"] = resolved_size
            result["variant_id"] = f"{catalog_id}:{resolved_size:g}"
        else:
            result["variant_id"] = catalog_id

        canonical_image = (
            (catalog_product.canonical_image if catalog_product is not None else None)
            or str(variant.get("canonical_image") or "").strip()
        )
        if canonical_image:
            result["canonical_image"] = canonical_image

        return result

    def _match_family(
        self,
        offer: Dict[str, Any],
        query: str,
        family: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        variant = self._family_variant_for_offer(offer, family)
        if variant is None:
            return None

        query_is_family = catalog_variant_key(query) in family["normalized_query_aliases"]
        requested = self._requested_variant(query, family)

        if not query_is_family and requested is None:
            # A generic family query may omit a registered audience suffix
            # (e.g. "Valentino Born in Roma Coral Fantasy" for Donna and Uomo).
            # Compare identity tokens after removing the registered brand, and
            # allow only a subset of the resolved variant identity. Concentration
            # markers remain intact in this normalization, so explicit EDP/EDT
            # queries cannot silently cross-match.
            query_identity = self._url_catalog_identity_text(
                self._remove_brand(query, family.get("brand", ""))
            )
            query_tokens = set(catalog_variant_key(query_identity).split())

            # Some registry brand labels contain extra wording, so remove their
            # tokens too rather than depending only on an exact phrase removal.
            brand_tokens = set(catalog_variant_key(family.get("brand", "")).split())
            query_tokens.difference_update(brand_tokens)

            variant_identity_tokens = set()
            for identity_value in (
                variant.get("canonical_name", ""),
                *variant.get("aliases", ()),
                *variant.get("normalized_aliases", ()),
            ):
                identity_text = self._url_catalog_identity_text(identity_value)
                identity_tokens = set(catalog_variant_key(identity_text).split())
                identity_tokens.difference_update(brand_tokens)
                variant_identity_tokens.update(identity_tokens)

            if not query_tokens or not query_tokens.issubset(variant_identity_tokens):
                return None
        elif not query_is_family and requested["canonical_name"] != variant["canonical_name"]:
            return None

        return self._build_family_result(offer, family, variant)

    @staticmethod
    def _query_offer_relevance(query: str, offer: Dict[str, Any]) -> float:
        """Score whether a raw offer is relevant to the user's query.

        Generic matching must not be allowed to turn an unrelated candidate
        into a result merely because that candidate exists in the central
        catalog.  Relevance is derived only from the query and the offer's
        product identity fields; it never depends on a retailer or product
        exception.

        The comparison treats the offer brand and product name as one identity
        phrase, which allows queries such as "Valentino Born in Roma" to match
        an offer whose brand is "Valentino" and name is "Born in Roma".
        """
        query_key = catalog_variant_key(query)
        if not query_key:
            return 0.0

        values = [
            first_value(offer, ProductMatcher.NAME_KEYS),
            first_value(offer, ProductMatcher.BRAND_KEYS),
        ]
        source = _nested_source(offer)
        values.extend(
            [
                first_value(source, ("source_name", "name", "title")),
                first_value(source, ("source_brand", "brand", "manufacturer")),
            ]
        )
        identity = catalog_variant_key(" ".join(v for v in values if v))
        if not identity:
            return 0.0

        query_tokens = set(query_key.split())
        identity_tokens = set(identity.split())
        if not query_tokens or not identity_tokens:
            return 0.0

        # Small grammatical/merchandising words carry no product identity.
        stop_tokens = {
            "a", "al", "alla", "and", "by", "da", "de", "del", "della",
            "di", "du", "e", "for", "from", "il", "in", "la", "le", "of",
            "per", "pour", "the", "un", "una", "uno",
        }
        query_tokens -= stop_tokens
        identity_tokens -= stop_tokens
        if not query_tokens:
            return 0.0

        intersection = len(query_tokens & identity_tokens)
        if intersection == len(query_tokens):
            return 1.0

        recall = intersection / len(query_tokens)
        precision = intersection / len(identity_tokens) if identity_tokens else 0.0
        return (
            2 * recall * precision / (recall + precision)
            if recall + precision
            else 0.0
        )

    def match(
        self,
        offer: Dict[str, Any],
        query: str,
    ) -> Optional[Dict[str, Any]]:
        started = time.perf_counter()

        store = str(offer.get("store") or "")
        raw_name = str(
            offer.get("name") or offer.get("title") or offer.get("product_name") or ""
        )

        # Fail closed when the offer's display metadata and destination URL
        # explicitly identify different bottle sizes. Retailer catalog rows can
        # retain a stale 100 ml title while pointing at a 150 ml product page;
        # resolving the family name alone would then attach that offer to the
        # wrong canonical size. Read only explicit ml/cl markers, not arbitrary
        # numbers such as product IDs.
        def explicit_size_from_text(value: Any) -> Optional[float]:
            match = re.search(r"\b(\d{1,4}(?:[.,]\d+)?)\s*(ml|cl)\b", str(value or ""), re.I)
            if not match:
                return None
            amount = float(match.group(1).replace(",", "."))
            return amount * 10 if match.group(2).lower() == "cl" else amount

        title_size = explicit_size_from_text(" ".join(
            str(offer.get(key) or "") for key in ("name", "title", "product_name", "size", "format")
        ))
        structured_size = offer.get("size_ml")
        if structured_size in (None, ""):
            structured_size = _nested_attribute_value(offer, "size_ml")
        try:
            structured_size = float(str(structured_size).replace(",", ".")) if structured_size not in (None, "") else None
        except (TypeError, ValueError):
            structured_size = None
        url_sizes = {
            parsed_size
            for raw_url in self._offer_url_identity_texts(offer)
            if (parsed_size := explicit_size_from_text(raw_url)) is not None
        }
        explicit_sizes = set(url_sizes)
        if title_size is not None:
            explicit_sizes.add(title_size)
        if structured_size is not None:
            explicit_sizes.add(structured_size)
        if len(explicit_sizes) > 1:
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    f"method=size_identity_mismatch sizes={sorted(explicit_sizes)!r}",
                    flush=True,
                )
            return None

        # Apply the same generic product-type exclusion used by catalog offer
        # resolution before entering the family matcher.  Otherwise a scraped
        # perfume-like title can override a URL that actually identifies soap,
        # shower gel, deodorant, a gift set, or another non-fragrance product.
        if self._is_non_fragrance_offer(offer):
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    "method=non_fragrance",
                    flush=True,
                )
            return None

        # Reject only decisive concentration conflicts. Retailer URL slugs may
        # use "parfum", "extrait" or "elixir" loosely, so those alone are not
        # sufficient evidence of a mismatch. EDT/EDP/EDC conflicts are decisive.
        title_concentration = normalize_concentration(raw_name)
        url_concentrations = {
            normalize_concentration(raw_url)
            for raw_url in self._offer_url_identity_texts(offer)
            if normalize_concentration(raw_url)
        }
        hard_concentrations = {"edt", "edp", "edc", "edt_intense", "edp_intense"}
        hard_url_tokens = url_concentrations & hard_concentrations
        if (
            title_concentration in hard_concentrations
            and hard_url_tokens
            and title_concentration not in hard_url_tokens
        ):
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    f"method=concentration_mismatch title={title_concentration!r} "
                    f"url={sorted(hard_url_tokens)!r}",
                    flush=True,
                )
            return None

        # Dior Eau Sauvage and Dior Sauvage are distinct product lines.
        title_identity = catalog_norm(" ".join(str(offer.get(key) or "") for key in ("name", "title", "product_name")))
        url_identity = catalog_norm(" ".join(self._offer_url_identity_texts(offer)))
        def dior_line_identity(value):
            if re.search(r"\beau sauvage\b", value):
                return "dior_eau_sauvage"
            if re.search(r"\bsauvage\b", value):
                return "dior_sauvage"
            return ""
        title_line = dior_line_identity(title_identity)
        url_line = dior_line_identity(url_identity)
        if title_line and url_line and title_line != url_line:
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    f"method=product_line_mismatch title={title_line!r} url={url_line!r}",
                    flush=True,
                )
            return None

        # Never treat samples/decants/testers as full-size fragrance offers.
        # This guard runs before family and generic matching, so removing bottle
        # size from identity normalization can never turn a sample into a product.
        identity_text = " ".join(
            str(offer.get(key) or "")
            for key in ("name", "title", "product_name")
        )
        if re.search(
            r"\b(?:sample|samples|probe|probes|proben|proef|proefje|proefjes|pröbchen|échantillon|échantillons|muestra|muestras|decant|decants|tester|testeur|testers)\b",
            identity_text,
            flags=re.I,
        ):
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    "method=sample_or_tester",
                    flush=True,
                )
            return None

        family = self._family_for_query(query)
        if family is not None:
            # A broad query can be an exact alias for one family and at the
            # same time a prefix/subphrase of a separately registered product
            # family (for example "Liquid Brun" vs "Liquid Brun Limited Edition").
            # Resolve an offer against those more-specific sibling families
            # first. This preserves separate canonical product identities and
            # relies on the same registry/offer identity checks as normal matching.
            query_key = catalog_variant_key(query)
            if query_key in family.get("normalized_query_aliases", ()):
                query_tokens = query_key.split()
                offer_identity_key = catalog_variant_key(
                    self._offer_text(offer) + " " + " ".join(self._offer_url_identity_texts(offer))
                )
                sibling_families = self._sibling_family_candidates(family, query)
                for sibling_family in sibling_families:
                    specific_aliases = sibling_family.get("normalized_query_aliases", ())
                    if not any(
                        len(alias.split()) > len(query_tokens)
                        and alias in offer_identity_key
                        for alias in specific_aliases
                    ):
                        continue
                    sibling_result = self._match_family(offer, query, sibling_family)
                    if sibling_result is not None:
                        result = sibling_result
                        break
                else:
                    result = self._match_family(offer, query, family)
            else:
                result = self._match_family(offer, query, family)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if result is None:
                if _matcher_diagnostics_enabled():
                    print(
                        "SCENTHUNTER: MATCHER_REJECTED "
                        f"store={store!r} name={raw_name!r} "
                        f"method=rejected elapsed_ms={elapsed_ms:.1f}",
                        flush=True,
                    )
                return None

            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_RESULT "
                    f"store={store!r} raw_name={raw_name!r} "
                    f"family_id={result.get('family_id')!r} "
                    f"canonical_name={result.get('canonical_name')!r} "
                    f"method={result.get('match_method')} elapsed_ms={elapsed_ms:.1f}",
                    flush=True,
                )
            return result

        # Generic queries still need a hard relevance gate before identity
        # matching.  Without this gate, an unrelated retailer candidate can
        # win solely because its name/URL happens to match a catalog product.
        # The query is checked against the offer's own brand/name evidence,
        # while family-registry searches continue through the stricter family
        # resolver above.  No retailer or product is hard-coded here.
        query_score = self._query_offer_relevance(query, offer)
        if query_score < 0.72:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_REJECTED "
                    f"store={store!r} name={raw_name!r} "
                    f"method=query_scope score={query_score:.4f} "
                    f"elapsed_ms={elapsed_ms:.1f}",
                    flush=True,
                )
            return None

        return self._match_generic(offer, query, started)

    def catalog_search_terms(self, query: str) -> List[str]:
        """Return generic catalog terms used only for retailer URL discovery.

        This does not accept or reject an offer. ProductMatcher.match() remains
        the sole identity decision. For a known family, expose canonical family
        variants and aliases so broad searches are not truncated by alphabetical
        URL ordering in a retailer catalog.
        """
        query = str(query or "").strip()
        if not query:
            return []

        terms: List[str] = [query]
        family = self._family_for_query(query)
        if family is not None:
            for variant in family.get("variants") or []:
                canonical = str(variant.get("canonical_name") or "").strip()
                if canonical and canonical not in terms:
                    terms.append(canonical)
                for alias in variant.get("aliases") or []:
                    alias = str(alias or "").strip()
                    if alias and alias not in terms:
                        terms.append(alias)

            # Broad family searches must also discover separately registered
            # products whose query aliases contain the searched family phrase.
            # Do not merge them: this only expands discovery terms; match()
            # still resolves every offer to its own canonical family identity.
            query_key = catalog_variant_key(query)
            query_tokens = query_key.split()
            for sibling_family in self.family_registry:
                if sibling_family is family:
                    continue
                if catalog_norm(sibling_family.get("brand", "")) != catalog_norm(family.get("brand", "")):
                    continue
                aliases = sibling_family.get("query_aliases") or ()
                for alias in aliases:
                    alias_text = str(alias or "").strip()
                    alias_key = catalog_variant_key(alias_text)
                    alias_tokens = alias_key.split()
                    if (
                        alias_text
                        and len(alias_tokens) > len(query_tokens)
                        and any(
                            alias_tokens[index:index + len(query_tokens)] == query_tokens
                            for index in range(len(alias_tokens) - len(query_tokens) + 1)
                        )
                        and alias_text not in terms
                    ):
                        terms.append(alias_text)

        return terms[:80]

    def build_identity_scope(self, query: str) -> List[Dict[str, Any]]:
        """Return compact, JSON-safe identity candidates for diagnostics.

        This is telemetry only: it uses the same central catalog/family data as
        the matcher and does not change matching decisions.
        """
        query = str(query or "").strip()
        if not query:
            return []

        normalized_query = catalog_variant_key(query)
        if not normalized_query:
            return []

        rows: List[Dict[str, Any]] = []
        seen: set[str] = set()

        # Catalog candidates use the same lexical scorer as query matching.
        for product in self.catalog:
            score, alias = self._query_candidate_score(query, product)
            if score < 0.55:
                continue
            key = product.catalog_id or f"{product.brand}::{product.name}"
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "catalog_id": product.catalog_id,
                    "brand": product.brand,
                    "family": product.family_name or product.name,
                    "variant": product.catalog_variant or product.name,
                    "canonical_name": product.name,
                    "confidence": round(min(1.0, score), 4),
                    "matched_alias": alias or product.name,
                    "source": "catalog",
                }
            )

        # Family-registry candidates are included when the query resolves to a
        # known family. They are identity knowledge, not a retailer-specific rule.
        family = self._family_for_query(query)
        if family is not None:
            family_name = str(family.get("family_name") or family.get("brand") or "").strip()
            brand = str(family.get("brand") or "").strip()
            family_id = str(family.get("family_id") or "").strip()
            for variant in family.get("variants") or []:
                canonical = str(variant.get("canonical_name") or "").strip()
                aliases = variant.get("aliases") or []
                values = [canonical, *aliases]
                best = 0.0
                best_alias = canonical
                q_tokens = set(normalized_query.split())
                for value in values:
                    candidate = catalog_variant_key(value)
                    if not candidate:
                        continue
                    c_tokens = set(candidate.split())
                    inter = len(q_tokens & c_tokens)
                    recall = inter / len(c_tokens) if c_tokens else 0.0
                    precision = inter / len(q_tokens) if q_tokens else 0.0
                    score = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
                    if normalized_query == candidate:
                        score = 1.0
                    if score > best:
                        best = score
                        best_alias = value
                if best < 0.55:
                    continue
                catalog_id = ""
                product = self._catalog_product_for_family_variant(family, variant)
                if product is not None:
                    catalog_id = product.catalog_id
                key = catalog_id or f"{family_id}::{canonical}"
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    {
                        "catalog_id": catalog_id,
                        "brand": brand,
                        "family": family_name,
                        "variant": canonical,
                        "canonical_name": canonical,
                        "confidence": round(min(1.0, best), 4),
                        "matched_alias": best_alias,
                        "source": "family_registry",
                    }
                )

        rows.sort(key=lambda item: (-float(item.get("confidence") or 0.0), str(item.get("canonical_name") or "")))
        return rows[:20]

    def build_query_scope(self, query: str) -> Dict[str, Any]:
        """Build a catalog-derived scope for the current retailer query.

        The scope is deliberately based only on catalog identity text.  It does
        not use images, prices, URLs or retailer-specific rules.
        """
        q = catalog_variant_key(query)
        q_tokens = set(q.split())
        candidates: List[CatalogProduct] = []

        for product in self.catalog:
            texts = [product.name, *product.aliases]
            normalized = [catalog_variant_key(value) for value in texts if value]
            best = 0.0
            for candidate in normalized:
                if not candidate:
                    continue
                c_tokens = set(candidate.split())
                if not q_tokens or not c_tokens:
                    continue
                inter = len(q_tokens & c_tokens)
                recall = inter / len(q_tokens)
                precision = inter / len(c_tokens)
                score = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
                if q == candidate:
                    score = 1.0
                elif q and (
                    candidate.startswith(q + " ")
                    or candidate.endswith(" " + q)
                    or (" " + q + " ") in (" " + candidate + " ")
                ):
                    # Phrase containment is useful for family/variant queries, but
                    # never use arbitrary substring containment.  Otherwise a
                    # short catalog name such as "Le" can become a candidate
                    # for an unrelated query simply because "le" occurs inside
                    # another word.
                    score = max(score, 0.90)
                elif len(q.split()) == 1 and q in c_tokens:
                    # Single-token family queries should keep their registered
                    # variants.
                    score = max(score, 0.75)
                best = max(best, score)
            if best >= 0.55:
                candidates.append(product)

        return {
            "query": query,
            "normalized_query": q,
            "candidates": candidates,
        }

    @staticmethod
    def _offer_url_identity_texts(offer: Dict[str, Any]) -> Tuple[str, ...]:
        """Return generic identity text derived from offer URLs.

        URLs are used only as a secondary identity signal when the retailer
        name is too generic.  The matcher never requires a particular retailer
        or a product-specific URL rule.
        """
        values: List[str] = []
        source = _nested_source(offer)
        for value in (
            offer.get("url"),
            offer.get("product_url"),
            source.get("url"),
            source.get("product_url"),
        ):
            text = str(value or "").strip()
            if not text:
                continue
            path = re.sub(r"[?#].*$", "", text)
            path = re.sub(r"^https?://", "", path, flags=re.I)
            path = re.sub(r"[^a-z0-9/]+", " ", path.lower())
            path = re.sub(r"\s*/\s*", "/", path)
            path = re.sub(r"\s+", " ", path).strip(" /")
            if path and path not in values:
                values.append(path)
        return tuple(values)

    @staticmethod
    @lru_cache(maxsize=16384)
    def _url_identity_text(value: str) -> str:
        """Normalize a URL path while retaining variant and concentration words."""
        text = normalize(value)
        text = re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:ml|cl|oz|fl oz)\b", " ", text)

        # Preserve concentration as a distinct token.  Collapsing
        # ``eau de parfum`` to plain ``parfum`` makes an EDP URL look identical
        # to a true Parfum variant, which is exactly the ambiguity this matcher
        # must avoid.
        concentration_replacements = (
            ("eau de parfum intense", "edp_intense"),
            ("intense eau de parfum", "edp_intense"),
            ("eau de toilette intense", "edt_intense"),
            ("intense eau de toilette", "edt_intense"),
            ("edp intense", "edp_intense"),
            ("intense edp", "edp_intense"),
            ("edt intense", "edt_intense"),
            ("intense edt", "edt_intense"),
            ("parfum intense", "parfum_intense"),
            ("intense parfum", "parfum_intense"),
            ("eau de parfum", "edp"),
            ("eau de toilette", "edt"),
            ("eau de cologne", "edc"),
            ("eau fraiche", "eau_fraiche"),
            ("extrait de parfum", "extrait"),
        )
        for phrase, token in concentration_replacements:
            text = re.sub(rf"\b{re.escape(phrase)}\b", f" {token} ", text, flags=re.I)

        text = re.sub(
            r"\b(?:spray|vapo|vaporisateur|refillable|refill)\b",
            " ",
            text,
            flags=re.I,
        )
        # Audience labels are merchandising metadata, not an instruction to
        # discard every identity token that follows them.  The previous
        # suffix-based rule turned "Hawas Women Eclat" into just "Hawas",
        # destroying the variant identity and allowing the first generic
        # Hawas variant (Hawas for Him) to win.
        text = re.sub(
            r"\b(?:man|men|woman|women|unisex)\b",
            " ",
            text,
            flags=re.I,
        )
        text = re.sub(r"\bz\d+\b.*$", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _url_catalog_identity_text(value: Any) -> str:
        """Normalize a catalog identity while preserving concentration evidence."""
        return ProductMatcher._url_identity_text(str(value or ""))

    @staticmethod
    def _format_identity_flags(value: Any) -> Dict[str, bool]:
        raw = str(value or "")
        normalized = catalog_norm(raw)
        patterns = {
            "is_tester": (r"\b(?:tester|testeur|probiergroesse)\b",),
            "is_refill": (r"\b(?:refill|recharge|ricarica|nachfullbar|navulbaar)\b",),
            "is_gift_set": (r"\b(?:gift set|coffret|geschenkset|confezione regalo|cadeauset)\b",),
            "is_mini": (r"\b(?:mini|miniature|minature|miniflasche|miniflesje)\b",),
        }
        flags = {
            key: any(re.search(pattern, normalized, flags=re.I) for pattern in values)
            for key, values in patterns.items()
        }
        flags["is_multi_pack"] = bool(
            re.search(r"(?<!\w)\d+\s*[x×]\s*\d+(?:[.,]\d+)?\s*(?:ml|cl|l)(?!\w)", raw, flags=re.I)
        )
        return flags

    def _identity_evidence_compatible(
        self,
        offer: Dict[str, Any],
        product_name: str,
        product_concentration: str = "",
        product_sizes: Sequence[float] = (),
        product_format_flags: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Reject explicit concentration, sellable-format, or size conflicts."""
        offer_name = self._offer_name(offer)
        supplied_concentration = normalize_concentration(
            first_value(offer, ("concentration",))
        )
        title_concentration = normalize_concentration(offer_name)
        if (
            supplied_concentration and title_concentration
            and supplied_concentration != title_concentration
        ):
            return False
        offer_concentration = title_concentration or supplied_concentration
        canonical_concentration = normalize_concentration(product_concentration)
        if (
            offer_concentration and canonical_concentration
            and offer_concentration != canonical_concentration
        ):
            return False

        offer_flags = self._format_identity_flags(offer_name)
        product_flags = self._format_identity_flags(product_name)
        for field_name in ("is_tester", "is_refill", "is_gift_set", "is_mini", "is_multi_pack"):
            explicit_value = (product_format_flags or {}).get(field_name)
            if explicit_value is not None:
                product_flags[field_name] = bool(explicit_value)
        if offer_flags != product_flags:
            return False

        resolved_size = size_ml(offer)
        if resolved_size is not None and product_sizes:
            try:
                if float(resolved_size) not in {float(value) for value in product_sizes}:
                    return False
            except (TypeError, ValueError):
                return False
        return True

    @staticmethod
    def _product_concentration(product: CatalogProduct) -> str:
        """Resolve a concentration descriptor that is safe to compare with an offer URL.

        Some catalog identities use a concentration word as part of the
        canonical variant name. In
        those cases the structured ``concentration`` value is identity
        metadata, not evidence that an URL's EDP/EDT descriptor must match
        ``Elixir``. Returning an empty comparison token preserves the variant
        identity score and lets the URL concentration remain descriptive.
        """
        concentration = normalize_concentration(product.concentration)
        name_text = catalog_norm(product.name)

        # A concentration word embedded in the canonical identity (for example
        # an identity token that also resembles a concentration descriptor)
        # is an identity token, not reliable evidence that the retailer URL's
        # concentration descriptor must agree with it.  Keep it in the lexical
        # identity score and remove it from the separate concentration penalty.
        if concentration and re.search(rf"\b{re.escape(concentration)}\b", name_text, flags=re.I):
            return ""

        inferred = normalize_concentration(product.name)
        if inferred and re.search(rf"\b{re.escape(inferred)}\b", name_text, flags=re.I):
            return ""
        return concentration or inferred

    @staticmethod
    def _prepare_offer_url_context(
        offer: Dict[str, Any],
    ) -> Tuple[Tuple[Tuple[Tuple[str, ...], ...], ...], Tuple[str, ...]]:
        prepared_urls: List[Tuple[Tuple[str, ...], ...]] = []
        for raw_url in ProductMatcher._offer_url_identity_texts(offer):
            path = raw_url.split("/", 1)[1] if "/" in raw_url else raw_url
            segments = [segment for segment in path.split("/") if segment]
            if not segments:
                segments = [path]

            variants: List[Tuple[str, ...]] = []
            for raw_variant in segments[-1:] + [path]:
                url_name = ProductMatcher._url_identity_text(raw_variant)
                if not url_name:
                    continue
                tokens = tuple(url_name.split())
                if tokens:
                    variants.append((raw_variant, *tokens))
            if variants:
                prepared_urls.append(tuple(variants))

        return tuple(prepared_urls), tuple(
            ProductMatcher._offer_brand(offer).split()
        )

    def _url_candidate_score(
        self,
        offer: Dict[str, Any],
        product: CatalogProduct,
        url_context: Optional[
            Tuple[Tuple[Tuple[Tuple[str, ...], ...], ...], Tuple[str, ...]]
        ] = None,
    ) -> Tuple[float, str]:
        best = 0.0
        best_specificity = -1
        matched_alias = ""

        if url_context is None:
            url_context = self._prepare_offer_url_context(offer)

        prepared_urls, brand_tokens = url_context
        product_cache = self._url_product_cache.get(id(product), ())
        if not product_cache:
            return 0.0, ""

        generic_url_tokens = {
            "www", "http", "https", "produit", "product",
            "products", "prodotto", "producto", "html", "aspx",
        }
        concentration_tokens = self._URL_CONCENTRATION_TOKENS

        for url_variants in prepared_urls:
            for variant_data in url_variants:
                raw_variant = variant_data[0]
                url_tokens_list = list(variant_data[1:])
                url_concentration = normalize_concentration(raw_variant)
                base_candidate_url_tokens = [
                    token for token in url_tokens_list
                    if token not in generic_url_tokens and not token.isdigit()
                ]
                base_counts = Counter(base_candidate_url_tokens)

                for (
                    alias,
                    c_tokens,
                    identity_candidate,
                    identity_c_tokens,
                    product_concentration,
                ) in product_cache:
                    # URL boilerplate is identical for every catalog alias.
                    # Precompute it once per URL variant, then only adjust the
                    # brand-token counts for each candidate alias.
                    counts = base_counts.copy()
                    for token in brand_tokens:
                        if token not in c_tokens:
                            counts.pop(token, None)
                        elif counts[token] > 1:
                            counts[token] -= 1
                    candidate_url_tokens = [
                        token for token in base_candidate_url_tokens
                        if counts[token] > 0
                    ]
                    if not candidate_url_tokens:
                        continue

                    # identity_c_tokens is precomputed as a frozenset when
                    # the catalog index is built; rebuilding it for every
                    # offer × candidate × alias dominated generic matching.
                    identity_candidate_token_set = identity_c_tokens
                    identity_url = " ".join(
                        token
                        for token in candidate_url_tokens
                        if token not in concentration_tokens
                        or token in identity_candidate_token_set
                    )

                    identity_url_tokens = set(identity_url.split())
                    identity_c_tokens_work = set(identity_c_tokens)
                    for token in brand_tokens:
                        identity_c_tokens_work.discard(token)
                        identity_url_tokens.discard(token)
                    if not identity_c_tokens_work or not identity_url_tokens:
                        continue

                    inter = len(identity_url_tokens & identity_c_tokens_work)
                    if not inter:
                        continue
                    recall = inter / len(identity_c_tokens_work)
                    precision = inter / len(identity_url_tokens)
                    score = (
                        2 * recall * precision / (recall + precision)
                        if recall + precision
                        else 0.0
                    )
                    if identity_url_tokens == identity_c_tokens_work:
                        score = 1.0

                    if url_concentration and product_concentration:
                        if url_concentration == product_concentration:
                            score += 0.03
                        else:
                            # A retailer URL explicitly identifying a different
                            # concentration is strong evidence of a different SKU,
                            # not a small ranking preference.
                            score *= 0.35

                    specificity = len(identity_c_tokens_work)
                    if (
                        score > best
                        or (abs(score - best) < 0.03 and specificity > best_specificity)
                    ):
                        best = score
                        best_specificity = specificity
                        matched_alias = alias

        return best, matched_alias

    @staticmethod
    def _query_candidate_score(offer_name: str, product: CatalogProduct) -> Tuple[float, str]:
        name = catalog_variant_key(offer_name)
        best = 0.0
        matched_alias = ""
        for alias in (product.name, *product.aliases):
            candidate = catalog_variant_key(alias)
            if not candidate:
                continue
            if name == candidate:
                return 1.0, alias
            n_tokens = set(name.split())
            c_tokens = set(candidate.split())
            inter = len(n_tokens & c_tokens)
            recall = inter / len(c_tokens) if c_tokens else 0.0
            precision = inter / len(n_tokens) if n_tokens else 0.0
            f = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
            if candidate in name:
                f = max(f, 0.92)
            if f > best:
                best = f
                matched_alias = alias
        return best, matched_alias

    def match_offer(
        self,
        offer: Dict[str, Any],
        query_scope: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Resolve a raw offer against the catalog-derived query scope.

        Unresolved offers are returned as ``status=unresolved`` rather than
        discarded.  Only an explicit non-fragrance/sample rejection is a hard
        rejection here.
        """
        if self._is_non_fragrance_offer(offer):
            return {"status": "rejected", "reject_reason": "non_fragrance"}

        # Reject a retailer listing when its displayed concentration conflicts
        # with the concentration explicitly encoded in its product URL. This
        # catches mislabeled listings such as "Sauvage Parfum" linking to EDT.
        offer_name_for_concentration = self._offer_name(offer)
        name_concentration = normalize_concentration(offer_name_for_concentration)
        url_concentrations = {
            normalize_concentration(raw_url)
            for raw_url in self._offer_url_identity_texts(offer)
            if normalize_concentration(raw_url)
        }
        if name_concentration and url_concentrations and name_concentration not in url_concentrations:
            return {"status": "rejected", "reject_reason": "concentration_mismatch"}

        # Family registry is the canonical family/variant knowledge layer.
        # Reuse the same resolver used by match() so family variants that are
        # known in family_registry.json are not incorrectly returned unresolved
        # merely because they are not yet materialized as catalog products.
        query = str(query_scope.get("query") or "").strip()
        family = self._family_for_query(query)
        if family is not None:
            family_result = self._match_family(offer, query, family)
            if family_result is not None:
                matched = {
                    "status": "matched",
                    "catalog_id": family_result.get("catalog_id"),
                    "brand": family_result.get("canonical_brand"),
                    "family": family_result.get("family_name"),
                    "variant": family_result.get("catalog_variant"),
                    "canonical_name": family_result.get("canonical_name"),
                    "confidence": family_result.get("match_score", 1.0),
                    "matched_alias": family_result.get("canonical_name"),
                }
                if family_result.get("size_ml") is not None:
                    matched["size_ml"] = family_result.get("size_ml")
                if family_result.get("variant_id"):
                    matched["variant_id"] = family_result.get("variant_id")
                if family_result.get("canonical_image"):
                    matched["canonical_image"] = family_result.get("canonical_image")
                return matched

        candidates = list(query_scope.get("candidates") or [])
        offer_name = self._offer_name(offer)
        offer_brand = self._offer_brand(offer)
        if not offer_name or not candidates:
            return {"status": "unresolved", "confidence": 0.0}

        best_product = None
        best_score = 0.0
        best_specificity = -1
        best_alias = ""

        eligible: List[CatalogProduct] = []
        eligible_ids: set[str] = set()
        for product in candidates:
            if offer_brand and product.normalized_brand:
                brand = normalize(product.brand)
                if offer_brand != brand and offer_brand not in brand and brand not in offer_brand:
                    continue
            eligible.append(product)
            eligible_ids.add(product.catalog_id)

        # Normalize the offer URL and brand tokens once. The URL scorer is
        # evaluated against many catalog products, so repeating this work per
        # product needlessly multiplies regex and string-processing cost.
        url_context = self._prepare_offer_url_context(offer)

        # Query scope is deliberately compact, but a retailer URL can contain
        # a more specific identity than the scraped/display name.  In that
        # situation the URL must be allowed to discover the stronger catalog
        # identity even when it was not present in the initial query scope.
        # This is catalog-wide and brand-bounded: it is not a retailer rule and
        # cannot pull an unrelated brand into the match.
        if offer_brand:
            for product in self.catalog:
                if product.catalog_id in eligible_ids:
                    continue
                if not product.normalized_brand:
                    continue
                brand = normalize(product.brand)
                if offer_brand != brand and offer_brand not in brand and brand not in offer_brand:
                    continue
                url_score, _ = self._url_candidate_score(offer, product, url_context)
                if url_score >= 0.72:
                    eligible.append(product)
                    eligible_ids.add(product.catalog_id)

        # First establish whether the URL contains a sufficiently specific
        # catalog identity.  If it does, use URL scores consistently across
        # all candidates so an exact generic name cannot defeat a more specific
        # variant found in the URL.
        url_matches = [
            (product, *self._url_candidate_score(offer, product, url_context))
            for product in eligible
        ]
        best_url_product = None
        best_url_score = 0.0
        best_url_specificity = -1
        best_url_alias = ""
        for product, url_score, url_alias in url_matches:
            specificity_key = self._variant_specificity_key(
                product.name, product.brand
            )
            specificity = len(set(specificity_key.split()))
            if (
                url_score > best_url_score
                or (
                    abs(url_score - best_url_score) < 0.03
                    and specificity > best_url_specificity
                )
            ):
                best_url_product = product
                best_url_score = url_score
                best_url_specificity = specificity
                best_url_alias = url_alias

        use_url_identity = best_url_product is not None and best_url_score >= 0.70

        for product, url_score, url_alias in url_matches:
            if use_url_identity:
                score, alias = url_score, url_alias
            else:
                score, alias = self._query_candidate_score(offer_name, product)

            specificity_key = self._variant_specificity_key(
                product.name, product.brand
            )
            specificity = len(set(specificity_key.split()))
            if (
                score > best_score
                or (
                    abs(score - best_score) < 0.03
                    and specificity > best_specificity
                )
            ):
                best_product = product
                best_score = score
                best_specificity = specificity
                best_alias = alias

        if best_product is None or best_score < 0.72:
            return {"status": "unresolved", "confidence": round(best_score, 4)}

        matched = {
            "status": "matched",
            "catalog_id": best_product.catalog_id,
            "brand": best_product.brand,
            "family": best_product.family_name or best_product.name,
            "variant": best_product.catalog_variant or best_product.name,
            "canonical_name": best_product.name,
            "confidence": round(min(1.0, best_score), 4),
            "matched_alias": best_alias,
        }
        resolved_size = size_ml(offer)
        if resolved_size is None and len(best_product.formats_ml) == 1:
            resolved_size = best_product.formats_ml[0]
        if resolved_size is not None:
            matched["size_ml"] = resolved_size
            matched["variant_id"] = f"{best_product.catalog_id}:{resolved_size:g}"
        else:
            matched["variant_id"] = best_product.catalog_id
        if best_product.canonical_image:
            matched["canonical_image"] = best_product.canonical_image
        return matched

    def _brand_compatible_products(
        self,
        normalized_brand: str,
    ) -> Tuple[CatalogProduct, ...]:
        """Return exactly the same brand-compatible set as the old scan.

        The old implementation recomputed normalize(product.brand) for every
        offer. Cache the result per normalized retailer brand instead. This is
        a blocking optimization only; the compatibility rule is unchanged.
        """
        if not normalized_brand:
            return tuple()

        cached = self._brand_compatible_cache.get(normalized_brand)
        if cached is not None:
            return cached

        eligible: List[CatalogProduct] = []
        for product in self.catalog:
            product_brand = self._normalized_brand_cache.get(id(product), "")
            if product_brand:
                if (
                    normalized_brand != product_brand
                    and normalized_brand not in product_brand
                    and product_brand not in normalized_brand
                ):
                    continue
            eligible.append(product)

        result = tuple(eligible)
        self._brand_compatible_cache[normalized_brand] = result
        return result

    def _brand_compatible_by_id(self, normalized_brand: str) -> Dict[int, CatalogProduct]:
        cached = self._brand_compatible_by_id_cache.get(normalized_brand)
        if cached is None:
            cached = {
                id(product): product
                for product in self._brand_compatible_products(normalized_brand)
            }
            self._brand_compatible_by_id_cache[normalized_brand] = cached
        return cached

    def _best_match(self, offer: Dict[str, Any], query: str = "") -> Tuple[Optional[CatalogProduct], str, float]:
        """Resolve a generic offer with identifiers, name evidence and URL identity.

        Candidate generation is indexed and lossless for the acceptance rules:
        a positive text score requires a shared text token, and a positive URL
        score requires a shared URL identity token. The authoritative scoring
        and tie-breaking rules remain unchanged.
        """
        gtin = identifier(offer, self.GTIN_KEYS)
        if gtin in self._by_gtin and len(self._by_gtin[gtin]) == 1:
            product = self._by_gtin[gtin][0]
            if self._identity_evidence_compatible(offer, product.name, self._product_concentration(product), product.formats_ml):
                return product, "gtin", 1.0
            return None, "identity_conflict", 0.0

        mpn = identifier(offer, self.MPN_KEYS)
        if mpn in self._by_mpn and len(self._by_mpn[mpn]) == 1:
            product = self._by_mpn[mpn][0]
            if self._identity_evidence_compatible(offer, product.name, self._product_concentration(product), product.formats_ml):
                return product, "mpn", 0.99
            return None, "identity_conflict", 0.0

        catalog_id = identifier(offer, self.CATALOG_KEYS)
        if catalog_id in self._by_catalog_id:
            product = self._by_catalog_id[catalog_id]
            if self._identity_evidence_compatible(offer, product.name, self._product_concentration(product), product.formats_ml):
                return product, "catalog_id", 0.98
            return None, "identity_conflict", 0.0

        brand = self._offer_brand(offer)
        name = self._offer_name(offer)
        if not name:
            return None, "none", 0.0

        normalized_brand = normalize(brand)
        if normalized_brand:
            eligible = list(self._brand_compatible_products(normalized_brand))
        else:
            eligible = list(self.catalog)
        eligible = [
            product for product in eligible
            if self._identity_evidence_compatible(
                offer, product.name, self._product_concentration(product), product.formats_ml
            )
        ]
        if not eligible:
            return None, "identity_conflict", 0.0

        # Generic identity resolution previously scanned a large portion of
        # the entire catalog for every offer when retailer metadata omitted the
        # brand. Use the selective query-token posting as a lossless prefilter
        # for multi-token queries: an accepted product identity must share at
        # least one identity token with the requested product line. If no
        # selective posting exists, preserve the original candidate set.
        query_tokens = set(catalog_clean_text(query).split()) if query else set()
        if not normalized_brand and len(query_tokens) >= 2 and eligible:
            query_postings = [
                self._text_token_index.get(token, set())
                for token in query_tokens
                if self._text_token_index.get(token)
            ]
            selective_query_postings = [
                posting for posting in query_postings
                if len(posting) <= max(64, len(self.catalog) // 50)
            ]
            if selective_query_postings:
                query_product_ids = set(min(selective_query_postings, key=len))
                narrowed = [product for product in eligible if id(product) in query_product_ids]
                if narrowed:
                    eligible = narrowed

        if normalized_brand:
            eligible_by_id = self._brand_compatible_by_id(normalized_brand)
        else:
            eligible_by_id = {id(product): product for product in eligible}

        # Text candidate generation: every accepted text score has at least one
        # shared token. Keep the old full-catalog behavior only as a safety
        # fallback when no indexed token is available.
        offer_text = catalog_clean_text(name)
        exact_products = [
            product for product in self._text_exact_index.get(offer_text, ())
            if id(product) in eligible_by_id
        ]
        # Lossy text normalization can collapse distinct canonical names
        # (for example "L'Homme" and "L Homme", or "Cafe" and "Café").
        # Such a collision is not identity evidence: only a uniquely
        # discriminating URL may resolve it; otherwise fail closed.
        ambiguous_exact_identity = len({
            product.catalog_id or str(id(product))
            for product in exact_products
        }) > 1
        if len(exact_products) == 1:
            # Exact title plus strong URL agreement is sufficient. This avoids
            # building/scoring the full text and URL candidate sets for common
            # persisted catalog offers, while retaining the fallback for any
            # ambiguous or contradictory URL.
            exact_product = exact_products[0]
            fast_url_context = self._prepare_offer_url_context(offer)
            fast_url_score, _ = self._url_candidate_score(
                offer, exact_product, fast_url_context
            )
            if fast_url_score >= 0.72:
                return exact_product, "exact_name", 1.0

        offer_tokens = set(offer_text.split())
        # Broad queries (for example a brand such as "Guerlain") produce many
        # retailer offers.  Common perfume words such as "eau", "de", "parfum"
        # and similar merchandising tokens can occur in a very large fraction
        # of the catalog.  Using every such posting makes the indexed matcher
        # effectively scan the whole brand catalog again for every offer.
        #
        # Candidate generation remains identity-safe: exact normalized names
        # are handled by _text_exact_index above, while fuzzy acceptance requires
        # a strong token overlap.  For the fuzzy path, prioritize the least
        # frequent offer tokens.  A candidate capable of reaching the existing
        # high text score will normally share one of these identity-bearing
        # tokens; common tokens are retained as a fallback when no selective
        # token exists.
        token_postings = [
            (token, self._text_token_index.get(token, set()))
            for token in offer_tokens
            if self._text_token_index.get(token)
        ]
        token_postings.sort(key=lambda item: (len(item[1]), item[0]))

        text_ids: set[int] = set()
        if token_postings:
            selective = [
                (token, postings)
                for token, postings in token_postings
                if len(postings) <= max(64, len(self.catalog) // 50)
            ]
            chosen = selective[:8] if selective else token_postings[:4]
            for _token, postings in chosen:
                text_ids.update(postings)

        text_products = [eligible_by_id[pid] for pid in text_ids if pid in eligible_by_id]

        # Exact normalized identity is the strongest text result. Multiple
        # catalog products sharing the exact identity remain subject to the
        # existing specificity/tie-breaking rules.
        if exact_products:
            best_text_product = None
            best_text_specificity = -1
            for product in exact_products:
                specificity = self._text_specificity(product)
                if (
                    best_text_product is None
                    or specificity > best_text_specificity
                ):
                    best_text_product = product
                    best_text_specificity = specificity
            best_text_score = 1.0
        else:
            best_text_product = None
            best_text_score = 0.0
            best_text_specificity = -1
            for product in text_products:
                score = self._text_score(brand, name, product)
                specificity = self._text_specificity(product)
                if (
                    score > best_text_score
                    or (
                        abs(score - best_text_score) < 0.03
                        and specificity > best_text_specificity
                    )
                ):
                    best_text_product = product
                    best_text_score = score
                    best_text_specificity = specificity

        # URL candidate generation is also lossless for positive URL scores:
        # _url_candidate_score cannot become positive without at least one
        # shared identity token after its generic/domain/brand filtering.
        url_context = self._prepare_offer_url_context(offer)
        url_ids: set[int] = set()
        prepared_urls, brand_tokens = url_context
        brand_token_set = set(brand_tokens)
        generic_url_tokens = {
            "www", "http", "https", "produit", "product",
            "products", "prodotto", "producto", "html", "aspx",
        }

        # URL identity has the same blocking problem as text identity: common
        # URL/concentration words can produce enormous posting sets.  Brand and
        # URL boilerplate never contribute to the positive identity score, so
        # exclude them before selecting the least frequent identity tokens.
        url_token_postings: List[Tuple[str, set[int]]] = []
        seen_url_tokens: set[str] = set()
        for url_variants in prepared_urls:
            for variant_data in url_variants:
                raw_variant = variant_data[0]
                url_tokens = ProductMatcher._url_identity_text(raw_variant).split()
                for token in url_tokens:
                    if token in seen_url_tokens:
                        continue
                    seen_url_tokens.add(token)
                    if token in generic_url_tokens or token in brand_token_set:
                        continue
                    postings = self._url_token_index.get(token)
                    if postings:
                        url_token_postings.append((token, postings))

        url_token_postings.sort(key=lambda item: (len(item[1]), item[0]))
        if url_token_postings:
            selective_url = [
                (token, postings)
                for token, postings in url_token_postings
                if len(postings) <= max(64, len(self.catalog) // 50)
            ]
            chosen_url = selective_url[:8] if selective_url else url_token_postings[:4]
            for _token, postings in chosen_url:
                url_ids.update(postings)

        url_products = [eligible_by_id[pid] for pid in url_ids if pid in eligible_by_id]
        if best_text_product is not None and best_text_score >= 0.94 and not ambiguous_exact_identity:
            # With near-exact text confidence, URL evidence can only override
            # the text match when a candidate is more specific. Skip scoring
            # all candidates that cannot possibly win that tie-break.
            url_products = [
                product for product in url_products
                if self._text_specificity(product) > best_text_specificity
            ]
            if not url_products:
                return best_text_product, (
                    "exact_name" if best_text_score >= 0.94 else "token_score"
                ), best_text_score
        best_url_product = None
        best_url_score = 0.0
        best_url_specificity = -1
        for product in url_products:
            score, _alias = self._url_candidate_score(offer, product, url_context)
            specificity = self._text_specificity(product)
            if (
                score > best_url_score
                or (
                    abs(score - best_url_score) < 0.03
                    and specificity > best_url_specificity
                )
            ):
                best_url_product = product
                best_url_score = score
                best_url_specificity = specificity

        if ambiguous_exact_identity:
            if best_url_product is None or best_url_score < 0.72:
                return None, "ambiguous_identity", best_text_score
            tied_url_products = []
            for candidate in url_products:
                candidate_score, _alias = self._url_candidate_score(
                    offer, candidate, url_context
                )
                if (
                    abs(candidate_score - best_url_score) < 0.03
                    and self._text_specificity(candidate) == best_url_specificity
                ):
                    tied_url_products.append(candidate)
            if len({
                product.catalog_id or str(id(product))
                for product in tied_url_products
            }) > 1:
                return None, "ambiguous_identity", best_url_score
            return best_url_product, "url_identity", best_url_score

        if best_url_product is not None and best_url_score >= 0.72:
            if (
                best_text_product is None
                or best_url_specificity > best_text_specificity
                or best_url_score - best_text_score >= 0.12
            ):
                return best_url_product, "url_identity", best_url_score

        if best_text_product is None or best_text_score < 0.86:
            return None, "none", best_text_score
        return best_text_product, (
            "exact_name" if best_text_score >= 0.94 else "token_score"
        ), best_text_score

    def _text_specificity(self, product: CatalogProduct) -> int:
        return self._text_specificity_cache.get(id(product), 0)

    def _text_score(
        self,
        brand: str,
        name: str,
        product: CatalogProduct,
    ) -> float:
        brand_score = 1.0 if brand and brand == product.normalized_brand else 0.0
        best = 0.0

        # Catalog-side normalization/tokenization is precomputed once in
        # ProductMatcher.__init__. The offer-side text is normalized once per
        # scoring call and then reused for every alias.
        offer_text = catalog_clean_text(name)
        offer_tokens = tuple(offer_text.split())
        offer_token_set = frozenset(offer_tokens)
        if not offer_tokens:
            return 0.0

        product_cache = self._text_product_cache.get(id(product), ())
        if not product_cache:
            return 0.45 if brand_score else 0.0
        candidates = product_cache

        for candidate, candidate_tokens, candidate_token_set in candidates:
            if not candidate_tokens:
                continue
            if offer_text == candidate:
                best = max(best, 1.0)
                continue

            # Exact contiguous token phrase. A single very short token is not
            # sufficient evidence because catalog identities such as ``Q`` or
            # ``X`` are too ambiguous; longer single-token identities are safe
            # only when they occur as an exact token.
            phrase_match = False
            if len(candidate_tokens) > 1 or len(candidate_tokens[0]) >= 4:
                width = len(candidate_tokens)
                for start_index in range(len(offer_tokens) - width + 1):
                    if offer_tokens[start_index:start_index + width] == candidate_tokens:
                        phrase_match = True
                        break

            if phrase_match:
                best = max(best, 1.0)
                continue

            intersection = len(offer_token_set & candidate_token_set)
            recall = intersection / len(candidate_token_set) if candidate_token_set else 0.0
            precision = intersection / max(1, len(offer_token_set))
            f_score = (
                2 * recall * precision / (recall + precision)
                if recall + precision
                else 0.0
            )

            best = max(best, f_score)

        return 0.45 + 0.55 * best if brand_score else 0.95 * best

    def _match_generic(
        self,
        offer: Dict[str, Any],
        query: str,
        started: float,
    ) -> Optional[Dict[str, Any]]:
        product, method, score = self._best_match(offer, query=query)
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        if product is None:
            if _matcher_diagnostics_enabled():
                print(
                    "SCENTHUNTER: MATCHER_UNRESOLVED "
                    f"store={offer.get('store', '')!r} "
                    f"name={offer.get('name', '')!r} "
                    f"score={score:.4f} elapsed_ms={elapsed_ms:.1f}",
                    flush=True,
                )
            return None

        result = dict(offer)
        result.update(
            {
                "catalog_id": product.catalog_id,
                "family_id": product.family_id,
                "family_name": product.family_name,
                "canonical_name": product.name,
                "canonical_brand": product.brand,
                "catalog_variant": product.catalog_variant or product.name,
                "match_method": method if method != "none" else "generic",
                "match_score": round(score, 4),
                "product_identity": product.catalog_id,
            }
        )

        resolved_size = size_ml(offer)
        if resolved_size is None and len(product.formats_ml) == 1:
            resolved_size = product.formats_ml[0]
        if resolved_size is not None:
            result["size_ml"] = resolved_size
            result["variant_id"] = f"{product.catalog_id}:{resolved_size:g}"
        else:
            result["variant_id"] = product.catalog_id
        if product.canonical_image:
            result["canonical_image"] = product.canonical_image

        if _matcher_diagnostics_enabled():
            print(
                "SCENTHUNTER: MATCHER_RESULT "
                f"store={offer.get('store', '')!r} "
                f"raw_name={offer.get('name', '')!r} "
                f"catalog_id={product.catalog_id!r} "
                f"canonical_name={product.name!r} "
                f"method={result['match_method']} score={score:.4f} "
                f"elapsed_ms={elapsed_ms:.1f}",
                flush=True,
            )
        return result


_MATCHER_CACHE: Dict[Tuple[int, int], ProductMatcher] = {}


def match_product(
    product: Dict[str, Any],
    query: str,
    catalog: Iterable[Dict[str, Any] | CatalogProduct] | Dict[str, Any],
    family_registry: Optional[Dict[str, Any] | Iterable[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve one scraper candidate through the single central matcher."""
    key = (id(catalog), id(family_registry))
    matcher = _MATCHER_CACHE.get(key)
    if matcher is None:
        matcher = ProductMatcher(
            catalog=catalog,
            family_registry=family_registry,
        )
        _MATCHER_CACHE[key] = matcher
    return matcher.match(product, query)


def offer_key(offer: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """Build a stable offer key without erasing commercial variant selectors."""
    store = normalize(
        offer.get("store") or _nested_source(offer).get("store") or ""
    )
    identity = normalize(
        offer.get("product_identity") or offer.get("catalog_id") or ""
    )
    resolved_size = size_ml(offer)
    size = "" if resolved_size is None else f"{resolved_size:g}"
    variant_identity = normalize(
        offer.get("variant_key") or offer.get("variant_id") or offer.get("variant_sku") or ""
    )
    raw_url = str(offer.get("url") or _nested_source(offer).get("url") or "").strip().lower()
    if not variant_identity and raw_url:
        query_match = re.search(
            r"[?&](?:variant|variant_id|id_product_attribute|combination_id)=([^&#]+)",
            raw_url, re.I,
        )
        fragment = raw_url.split("#", 1)[1].strip("/") if "#" in raw_url else ""
        if query_match:
            variant_identity = "selector " + query_match.group(1)
        elif fragment and re.search(
            r"\d+.*(?:size|tama|ml|variant|attribute|combination)|"
            r"(?:size|tama|ml|variant|attribute|combination).*\d+", fragment, re.I,
        ):
            variant_identity = "fragment " + fragment
    # Remove tracking/query noise from the base URL but retain selector identity
    # separately so two sellable variants of one product remain distinct.
    url = raw_url.split("#", 1)[0].split("?", 1)[0]
    if variant_identity:
        url = f"{url}|{variant_identity}"
    return store, identity, size, url


def attach_matches(
    offers: Iterable[Dict[str, Any]],
    catalog: Iterable[Dict[str, Any] | CatalogProduct] | Dict[str, Any],
    family_registry: Optional[Dict[str, Any] | Iterable[Dict[str, Any]]] = None,
    query: str = "",
) -> List[Dict[str, Any]]:
    matcher = ProductMatcher(catalog, family_registry=family_registry)
    output: List[Dict[str, Any]] = []
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        matched = matcher.match(offer, query)
        if matched is not None:
            output.append(matched)
    return output
