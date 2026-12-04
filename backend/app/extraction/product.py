"""Fetch a known retailer product reference and preserve its raw evidence.

Retailer-specific transport and parsing stay in app.connectors. This module
provides the shared extraction boundary consumed by background workers.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Mapping

from app.connectors.base import StoreConnector


@dataclass(frozen=True, slots=True)
class ConnectorProvenance:
    """Uniform fetch provenance kept separate from untouched retailer evidence."""

    connector_key: str
    external_product_id: str
    retrieved_at: str
    source: str | None = None
    source_updated_at: str | None = None
    source_reference: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "connector_key": self.connector_key,
            "external_product_id": self.external_product_id,
            "retrieved_at": self.retrieved_at,
            "source": self.source,
            "source_updated_at": self.source_updated_at,
            "source_reference": self.source_reference,
        }


@dataclass(frozen=True, slots=True)
class ExtractedProductRecord:
    external_product_id: str
    raw_payload: dict[str, Any]
    provenance: ConnectorProvenance


async def extract_product_record(
    connector: StoreConnector, external_product_id: str
) -> ExtractedProductRecord | None:
    """Fetch one known retailer item; return the untouched source record.

    No parsing, canonical matching, persistence or offer publication occurs
    here. A missing product returns None; malformed connector output fails
    closed instead of being silently converted into an empty offer.
    """
    identifier = str(external_product_id or "").strip()
    if not identifier:
        raise ValueError("external_product_id is required")
    raw = await connector.fetch_product(identifier)
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise TypeError("connector fetch_product must return a mapping or None")
    payload = dict(raw)
    if not payload.get("external_product_id"):
        payload["external_product_id"] = identifier
    source_updated_at = payload.get("source_updated_at")
    source_reference = payload.get("product_url") or payload.get("url")
    return ExtractedProductRecord(
        external_product_id=identifier,
        raw_payload=payload,
        provenance=ConnectorProvenance(
            connector_key=str(getattr(connector, "store_key", "unspecified")),
            external_product_id=identifier,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            source=str(payload.get("source")) if payload.get("source") is not None else None,
            source_updated_at=str(source_updated_at) if source_updated_at is not None else None,
            source_reference=str(source_reference) if source_reference is not None else None,
        ),
    )


async def extract_price_stock_observation(
    connector: StoreConnector, external_product_id: str
) -> dict[str, Any]:
    """Fetch one known offer's price/stock evidence without applying pricing rules."""
    identifier = str(external_product_id or "").strip()
    if not identifier:
        raise ValueError("external_product_id is required")
    raw = await connector.fetch_price_and_stock(identifier)
    if not isinstance(raw, Mapping):
        raise TypeError("connector fetch_price_and_stock must return a mapping")
    return dict(raw)

async def extract_offer_records(
    connector: StoreConnector, product_key: str
) -> tuple[ExtractedProductRecord, ...]:
    """Fetch all distinct retailer offer records for one discovered product.

    Each returned record must retain a stable retailer product identifier.
    A single legacy record may inherit the requested key for compatibility;
    multiple records may not, because doing so would collapse distinct items
    into one StoreProduct identity. Raw retailer mappings remain untouched
    except for adding that missing identifier in the single-record fallback.
    """
    identifier = str(product_key or "").strip()
    if not identifier:
        raise ValueError("product_key is required")

    fetch_offers = getattr(connector, "fetch_offers", None)
    if not callable(fetch_offers):
        # Compatibility for test doubles and transitional adapters that only
        # implement the original one-product fetch contract.
        raw_product = await connector.fetch_product(identifier)
        raw_offers = () if raw_product is None else (raw_product,)
    else:
        raw_offers = await fetch_offers(identifier)

    if not isinstance(raw_offers, Sequence) or isinstance(raw_offers, (str, bytes, bytearray)):
        raise TypeError("connector fetch_offers must return a sequence of mappings")
    if any(not isinstance(item, Mapping) for item in raw_offers):
        raise TypeError("every connector offer must be a mapping")
    if len(raw_offers) > 1 and any(
        not str(item.get("external_product_id") or "").strip()
        for item in raw_offers
    ):
        raise ValueError(
            "multiple offers require a distinct external_product_id for every item"
        )

    extracted: list[ExtractedProductRecord] = []
    seen_ids: set[str] = set()
    for raw in raw_offers:
        payload = dict(raw)
        external_id = str(payload.get("external_product_id") or "").strip()
        if not external_id:
            external_id = identifier
            payload["external_product_id"] = external_id
        if external_id in seen_ids:
            raise ValueError(
                "fetch_offers returned duplicate external_product_id values; "
                "distinct retailer items must not share StoreProduct identity"
            )
        seen_ids.add(external_id)
        source_updated_at = payload.get("source_updated_at")
        source_reference = payload.get("product_url") or payload.get("url")
        extracted.append(
            ExtractedProductRecord(
                external_product_id=external_id,
                raw_payload=payload,
                provenance=ConnectorProvenance(
                    connector_key=str(getattr(connector, "store_key", "unspecified")),
                    external_product_id=external_id,
                    retrieved_at=datetime.now(timezone.utc).isoformat(),
                    source=str(payload.get("source")) if payload.get("source") is not None else None,
                    source_updated_at=(
                        str(source_updated_at) if source_updated_at is not None else None
                    ),
                    source_reference=(
                        str(source_reference) if source_reference is not None else None
                    ),
                ),
            )
        )
    return tuple(extracted)

