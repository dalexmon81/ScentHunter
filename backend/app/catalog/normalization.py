"""Conservative, market-aware normalization for canonical fragrance identities.

Retailer identifiers and GTINs are separate namespaces. Normalization never
turns a retailer SKU into a GTIN and never treats an uncertain pack size as a
single-bottle volume.
"""
from __future__ import annotations

__all__ = [
    "CanonicalIdentity", "GtinNormalization", "build_identity",
    "extract_concentration", "extract_format_flags", "extract_size_from_text",
    "extract_size_ml", "normalize_brand", "normalize_fragrance_name",
    "normalize_gtin", "normalize_retailer_product_id", "normalize_text",
    "parse_gtin",
]

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

_SPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_NUMBER_RE = r"(?:\d+(?:[.,]\d+)?)"
_VOLUME_RE = re.compile(
    rf"(?<!\w)({_NUMBER_RE})\s*(fl\s*oz|fluid\s*ounces?|millilit(?:er|re)s?|ml|cl|lit(?:er|re)s?|l|oz)(?!\w)",
    re.I,
)
_MULTI_PACK_RE = re.compile(
    rf"(?<!\w)(\d+)\s*[x×]\s*({_NUMBER_RE})\s*(ml|cl|l|millilit(?:er|re)s?)(?!\w)",
    re.I,
)

_MULTI_PACK_TEXT_RE = re.compile(
    r"(?<!\w)(?:(?:pack|set|bundle|lot)\s+(?:of|de|di|von|van)\s+\d+"
    r"|\d+\s*(?:pack|packs|set|sets|er\s+pack|pieces|pcs|pezzi|flaschen|"
    r"flacons|flaconi|flesjes))(?!\w)",
    re.I,
)


def _has_multi_pack(value: str | None) -> bool:
    normalized = normalize_text(value)
    return bool(
        _MULTI_PACK_RE.search(value or "")
        or _MULTI_PACK_TEXT_RE.search(normalized)
    )


# These are lexical aliases, not fuzzy or substring matches. Database aliases
# remain the source of truth for retailer-specific and newly reviewed names.
# Retailer gender suffixes can follow the size (Parfumzentrum: "... Parfum
# 50 ml (man)"), so once volume is stripped "parfum" sits before "man" and
# must still read as the concentration marker, not as part of the name.
_GENDER_SUFFIX_TOKENS = frozenset("man woman men women homme femme uomo donna herren damen".split())
_BRAND_ALIASES = {
    "christian dior": "dior",
    "dior": "dior",
    "nishane istanbul": "nishane",
    "nishane": "nishane",
}

_CONCENTRATION_ALIASES = {
    "eau de parfum": "edp",
    "eau parfum": "edp",
    "eau de toilette": "edt",
    "eau toilette": "edt",
    "eau de cologne": "edc",
    "eau cologne": "edc",
    "eau fraiche": "eau_fraiche",
    "eau fraiche parfumee": "eau_fraiche",
    "extrait de parfum": "extrait",
    "parfum extrait": "extrait",
    "parfum extract": "extrait",
    "parfum extrakt": "extrait",
    # Seed catalogues store e.g. Azzaro The Most Wanted Parfum with
    # concentration "Parfum Intense"; without this alias it normalized
    # to None, so the canonical variant could never match and even a
    # correct retailer association read as a concentration conflict.
    "parfum intense": "parfum",
    "estratto di profumo": "extrait",
    # Sabina (ES) explicit concentration field / titles in Spanish.
    "agua de perfume": "edp",
    "agua de colonia": "edc",
    "extracto de perfume": "extrait",
    "acqua di profumo": "edp",
    "acqua di toilette": "edt",
    "acqua di colonia": "edc",
    "edp": "edp",
    "edt": "edt",
    "edc": "edc",
    "extrait": "extrait",
    "parfum": "parfum",
}
_MARKET_CONCENTRATION_ALIASES = {
    "LU": {"eau fraiche": "eau_fraiche", "eau fraiche parfumee": "eau_fraiche"},
    "BE": {"eau fraiche": "eau_fraiche", "eau fraiche parfumee": "eau_fraiche"},
    "FR": {"eau fraiche": "eau_fraiche", "eau fraiche parfumee": "eau_fraiche"},
    "DE": {"parfum extrakt": "extrait"},
    "IT": {
        "estratto di profumo": "extrait",
        "acqua di profumo": "edp",
        "acqua di toilette": "edt",
        "acqua di colonia": "edc",
    },
    "NL": {"parfum extract": "extrait"},
}
_ALL_CONCENTRATION_ALIASES = {
    **_CONCENTRATION_ALIASES,
    **{phrase: code for aliases in _MARKET_CONCENTRATION_ALIASES.values()
       for phrase, code in aliases.items()},
}
_CONCENTRATION_PATTERNS = tuple(
    sorted(_ALL_CONCENTRATION_ALIASES, key=len, reverse=True)
)


def _concentration_phrase_pattern(phrase: str) -> str:
    if phrase == "parfum intense":
        # "Eau de Parfum Intense" is an EDP (and "Extrait de Parfum
        # Intense" an extrait): the "parfum intense" tail of those
        # phrases must not be read as the Parfum concentration, or
        # EDP Intense collapses onto Parfum Intense.
        return (
            r"(?<!eau de )(?<!eau )(?<!extrait de )"
            r"(?<!\w)parfum intense(?!\w)"
        )
    return rf"(?<!\w){re.escape(phrase)}(?!\w)"
_FORMAT_PATTERNS = {
    "is_tester": ("tester", "testeur", "probiergroesse"),
    "is_refill": ("refill", "recharge", "ricarica", "nachfullbar", "navulbaar"),
    "is_gift_set": ("gift set", "coffret", "geschenkset", "confezione regalo", "cadeauset"),
    "is_mini": ("mini", "miniature", "minature", "miniflasche", "miniflesje"),
}

_METRIC_UNITS = {
    "ml": Decimal("1"),
    "milliliter": Decimal("1"),
    "milliliters": Decimal("1"),
    "millilitre": Decimal("1"),
    "millilitres": Decimal("1"),
    "cl": Decimal("10"),
    "l": Decimal("1000"),
    "liter": Decimal("1000"),
    "liters": Decimal("1000"),
    "litre": Decimal("1000"),
    "litres": Decimal("1000"),
    # International perfume listings use US fluid ounces unless explicitly stated otherwise.
    "floz": Decimal("29.5735295625"),
    "fluidounce": Decimal("29.5735295625"),
    "fluidounces": Decimal("29.5735295625"),
}


def normalize_text(value: str | None) -> str:
    """Unicode NFKC/casefold, remove accents and punctuation, collapse spaces."""
    if value is None:
        return ""
    compatible = unicodedata.normalize("NFKC", str(value))
    decomposed = unicodedata.normalize("NFKD", compatible.casefold())
    unaccented = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    return _SPACE_RE.sub(
        " ",
        _NON_ALNUM_RE.sub(" ", unaccented.replace("&", " and ")),
    ).strip()


def normalize_brand(value: str | None) -> str:
    """Normalize a complete brand label; never match brand substrings."""
    normalized = normalize_text(value)
    return _BRAND_ALIASES.get(normalized, normalized)


def normalize_retailer_product_id(value: Any) -> str | None:
    """Normalize a retailer-local ID without changing its case or leading zeroes.

    This is intentionally not GTIN normalization. IDs remain scoped by store
    and are treated as opaque, case-sensitive retailer values.
    """
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return None
    result = unicodedata.normalize("NFKC", str(value)).strip()
    if not result or any(ord(char) < 32 for char in result):
        return None
    return result


@dataclass(frozen=True)
class GtinNormalization:
    source_value: str
    normalized_gtin: str | None
    valid: bool
    reason: str


def parse_gtin(value: Any) -> GtinNormalization:
    """Validate a GS1 GTIN-8/12/13/14 and retain the original supplied value."""
    if value is None or isinstance(value, bool):
        return GtinNormalization(str(value), None, False, "missing_or_non_string_gtin")
    raw = str(value).strip()
    if not raw:
        return GtinNormalization(raw, None, False, "empty_gtin")
    if not re.fullmatch(r"[0-9\s-]+", raw):
        return GtinNormalization(raw, None, False, "gtin_contains_non_numeric_characters")
    digits = re.sub(r"[\s-]", "", raw)
    if len(digits) not in {8, 12, 13, 14}:
        return GtinNormalization(raw, None, False, "unsupported_gtin_length")
    body = digits[:-1]
    weighted_sum = sum(
        int(digit) * (3 if (len(body) - 1 - index) % 2 == 0 else 1)
        for index, digit in enumerate(body)
    )
    expected = (10 - weighted_sum % 10) % 10
    if expected != int(digits[-1]):
        return GtinNormalization(raw, None, False, "invalid_gtin_check_digit")
    return GtinNormalization(raw, digits, True, "valid_gs1_gtin")


def normalize_gtin(value: Any) -> str | None:
    """Compatibility helper returning a valid normalized GTIN or None."""
    result = parse_gtin(value)
    return result.normalized_gtin if result.valid else None


def extract_concentration(value: str | None, *, market: str | None = None) -> str | None:
    """Recognize explicit concentration terms across LU/BE/FR/DE/IT/NL listings.

    Unknown terms remain unknown. The generic word 'parfum' is only accepted
    when it is the entire value or a trailing concentration marker.
    """
    normalized = normalize_text(value)
    if not normalized:
        return None
    market_code = market.strip().upper() if isinstance(market, str) else None
    if market_code in _MARKET_CONCENTRATION_ALIASES:
        for phrase, concentration in sorted(
            _MARKET_CONCENTRATION_ALIASES[market_code].items(),
            key=lambda item: len(item[0]), reverse=True,
        ):
            if re.search(_concentration_phrase_pattern(phrase), normalized):
                return concentration
    for phrase in _CONCENTRATION_PATTERNS:
        if phrase == "parfum":
            # "parfum" (FR/DE) and Spanish "perfume" are generic words:
            # accept only as entire value or trailing concentration
            # marker (optionally spray/vapo, size, gender suffix), never
            # inside a fragrance name.
            if normalized in {"parfum", "perfume"} or re.search(
                r"(?<!\w)(?:parfum|perfume)(?:\s+(?:natural\s+)?(?:spray|vap|vapo|vaporisateur))?"
                r"(?:\s+\d+(?:[.,]\d+)?\s*(?:ml|cl|l|oz))?"
            r"(?:\s+(?:man|woman|men|women|homme|femme|uomo|donna|herren|damen))?$",
                normalized,
            ):
                return "parfum"
            continue
        if re.search(_concentration_phrase_pattern(phrase), normalized):
            return _ALL_CONCENTRATION_ALIASES[phrase]
    return None


def extract_size_ml(value: Any) -> int | None:
    """Accept only positive integral millilitres from a numeric ML field."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return int(amount) if amount > 0 and amount == amount.to_integral_value() else None


def extract_size_from_text(value: str | None) -> int | None:
    """Convert one unambiguous volume to whole ml; assume US fl oz for perfume listings."""
    if not value:
        return None
    if _has_multi_pack(value):
        return None
    matches = list(_VOLUME_RE.finditer(value))
    if len(matches) != 1:
        return None
    match = matches[0]
    unit = normalize_text(match.group(2)).replace(" ", "")
    if unit not in _METRIC_UNITS:
        return None
    try:
        amount = Decimal(match.group(1).replace(",", ".")) * _METRIC_UNITS[unit]
    except InvalidOperation:
        return None
    if amount <= 0:
        return None
    # Perfume bottle sizes are sold in nominal metric sizes. A label such as
    # 3.4 US fl oz is the customary equivalent of a 100 ml bottle; snap only
    # fluid-ounce conversions that land within 1 ml of a common nominal size.
    if unit in {"floz", "fluidounce", "fluidounces"}:
        nominal_sizes = (5, 7, 10, 15, 20, 30, 40, 50, 60, 75, 80, 90, 100, 125, 150, 200, 250)
        nearest = min(nominal_sizes, key=lambda size: abs(amount - Decimal(size)))
        if abs(amount - Decimal(nearest)) <= Decimal("1"):
            return nearest
    # Canonical size is stored as integer ml; retain the untouched source title.
    return int(amount.quantize(Decimal("1"), rounding="ROUND_HALF_UP"))


def extract_format_flags(value: str | None) -> dict[str, bool]:
    """Detect explicit sellable format markers, including multilingual variants."""
    normalized = normalize_text(value)
    result = {
        field: any(
            re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized)
            for alias in aliases
        )
        for field, aliases in _FORMAT_PATTERNS.items()
    }
    result["is_multi_pack"] = _has_multi_pack(value)
    return result


def normalize_fragrance_name(value: str | None) -> str:
    """Remove explicit concentration/volume/format suffixes without deleting names.

    In particular, 'Eau d'Issey' and 'Parfum d'Empire' are retained: generic
    'eau' and 'de' tokens are not globally discarded.
    """
    source = str(value or "")
    source = _MULTI_PACK_RE.sub(" ", source)
    source = _MULTI_PACK_TEXT_RE.sub(" ", source)
    source = _VOLUME_RE.sub(" ", source)
    normalized = normalize_text(source)
    if not normalized:
        return ""
    # Remove known multiword concentration phrases, longest first.
    for phrase in _CONCENTRATION_PATTERNS:
        if phrase == "parfum":
            continue
        normalized = re.sub(
            _concentration_phrase_pattern(phrase), " ", normalized
        )
    tokens = normalized.split()
    removable = {
        "edp", "edt", "edc", "extrait", "tester", "testeur",
        "refill", "recharge", "ricarica", "coffret", "geschenkset",
        "cadeauset", "mini", "miniature", "minature", "spray", "vap",
        "vapo", "vaporisateur",
    }
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in removable:
            index += 1
            continue
        if token in {"parfum", "perfume"} and (
            index == len(tokens) - 1
            or (index + 1 < len(tokens) and re.fullmatch(r"\d+(?:[.,]\d+)?", tokens[index + 1]))
            or (
                index + 1 < len(tokens)
                and tokens[index + 1]
                in {"spray", "vap", "vapo", "vaporisateur"} | _GENDER_SUFFIX_TOKENS
                and all(
                    tail
                    in {"spray", "vap", "vapo", "vaporisateur", "natural", "ml", "cl", "l", "oz"}
                    | _GENDER_SUFFIX_TOKENS
                    or re.fullmatch(r"\d+(?:[.,]\d+)?", tail)
                    for tail in tokens[index + 1:]
                )
            )
        ):
            index += 1
            continue
        if re.fullmatch(r"\d+(?:[.,]\d+)?", token) and index + 1 < len(tokens):
            if tokens[index + 1] in {"ml", "cl", "l", "oz", "vap"}:
                index += 2
                continue
        if token in {"ml", "cl", "oz", "vap"}:
            index += 1
            continue
        result.append(token)
        index += 1
    return " ".join(result).strip()


@dataclass(frozen=True)
class CanonicalIdentity:
    brand: str
    fragrance: str
    concentration: str | None
    size_ml: int | None
    is_tester: bool | None
    is_refill: bool | None
    is_gift_set: bool | None
    is_mini: bool | None
    is_multi_pack: bool | None = None

    @property
    def canonical_key(self) -> str:
        """Versioned, deterministic key; unknown values never become wildcards."""
        fields = (
            "v2",
            self.brand or "unknown",
            self.fragrance or "unknown",
            self.concentration or "unknown",
            str(self.size_ml) if self.size_ml is not None else "unknown",
            "tester" if self.is_tester is True else "regular" if self.is_tester is False else "unknown",
            "refill" if self.is_refill is True else "standard" if self.is_refill is False else "unknown",
            "gift_set" if self.is_gift_set is True else "single" if self.is_gift_set is False else "unknown",
            "mini" if self.is_mini is True else "standard" if self.is_mini is False else "unknown",
            "multi_pack" if self.is_multi_pack is True else "single_pack" if self.is_multi_pack is False else "unknown",
        )
        return "|".join(fields)


def build_identity(
    *,
    brand: str | None,
    fragrance_name: str | None,
    title: str | None = None,
    concentration: str | None = None,
    size_ml: Any = None,
    is_tester: bool | None = None,
    is_refill: bool | None = None,
    is_gift_set: bool | None = None,
    is_mini: bool | None = None,
    is_multi_pack: bool | None = None,
    market: str | None = None,
) -> CanonicalIdentity:
    """Build a conservative canonical identity from explicit source evidence."""
    full_title = title or fragrance_name or ""
    title_is_authoritative = bool(title and str(title).strip())
    flags = extract_format_flags(title if title_is_authoritative else None)
    resolved_concentration = (
        extract_concentration(concentration, market=market)
        or extract_concentration(full_title, market=market)
    )
    resolved_size = extract_size_ml(size_ml)
    if resolved_size is None:
        resolved_size = extract_size_from_text(full_title)
    return CanonicalIdentity(
        brand=normalize_brand(brand),
        fragrance=normalize_fragrance_name(fragrance_name or full_title),
        concentration=resolved_concentration,
        size_ml=resolved_size,
        is_tester=flags["is_tester"] if is_tester is None and title_is_authoritative else is_tester,
        is_refill=flags["is_refill"] if is_refill is None and title_is_authoritative else is_refill,
        is_gift_set=flags["is_gift_set"] if is_gift_set is None and title_is_authoritative else is_gift_set,
        is_mini=flags["is_mini"] if is_mini is None and title_is_authoritative else is_mini,
        is_multi_pack=(
            True if flags["is_multi_pack"] else is_multi_pack
            if is_multi_pack is not None else False if title_is_authoritative else None
        ),
    )
