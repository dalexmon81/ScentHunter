"""Fetch a known retailer product reference and preserve its raw evidence.

Retailer-specific transport and parsing stay in app.connectors. This module
provides the shared extraction boundary consumed by background workers.
"""
from __future__ import annotations

from dataclasses import dataclass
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
