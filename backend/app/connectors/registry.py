"""Single registry for retailer connector and persistence selection.

The registry selects adapters and persistence policy only. Retailer parsers,
transport, and persistence implementations remain in their existing modules.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Callable


class PersistenceStrategy(str, Enum):
    SHARED = "shared"
    BPLATZ_PHASE2 = "bplatz_phase2"
    NOTINO_FEED = "notino_feed"


@dataclass(frozen=True, slots=True)
class ConnectorRegistration:
    store_slug: str
    connector_key: str
    persistence_strategy: PersistenceStrategy


_REGISTRATIONS = {
    "notino-fr": ConnectorRegistration(
        "notino-fr", "notino", PersistenceStrategy.NOTINO_FEED,
    ),
    "bplatz": ConnectorRegistration(
        "bplatz", "bplatz", PersistenceStrategy.BPLATZ_PHASE2,
    ),
    "deloox-be": ConnectorRegistration(
        "deloox-be", "deloox", PersistenceStrategy.SHARED,
    ),
    "sabina-es": ConnectorRegistration(
        "sabina-es", "sabina", PersistenceStrategy.SHARED,
    ),
    "easycosmetic-de": ConnectorRegistration(
        "easycosmetic-de", "easycosmetic", PersistenceStrategy.SHARED,
    ),
    "parfumzentrum-de": ConnectorRegistration(
        "parfumzentrum-de", "parfumzentrum", PersistenceStrategy.SHARED,
    ),
    # Keep the already registered additional legacy stores available.
    "orioudh": ConnectorRegistration(
        "orioudh", "orioudh", PersistenceStrategy.SHARED,
    ),
    "parfumcity-nl": ConnectorRegistration(
        "parfumcity-nl", "parfumcity", PersistenceStrategy.SHARED,
    ),
    "perfumemarket": ConnectorRegistration(
        "perfumemarket", "perfumemarket", PersistenceStrategy.SHARED,
    ),
}

CONNECTOR_REGISTRY = MappingProxyType(_REGISTRATIONS)


def resolve_connector_registration(store_slug: str) -> ConnectorRegistration:
    """Resolve an exact catalog store slug; never guess by retailer name."""
    if not isinstance(store_slug, str) or not store_slug.strip():
        raise ValueError("store_slug is required")
    registration = CONNECTOR_REGISTRY.get(store_slug)
    if registration is None:
        raise ValueError(f"no connector registration for store {store_slug}")
    return registration


def build_store_connector(store_slug: str):
    """Build the registered connector lazily, preserving scraper import isolation."""
    registration = resolve_connector_registration(store_slug)
    if registration.persistence_strategy is PersistenceStrategy.NOTINO_FEED:
        from app.connectors.notino_feed import NotinoAffiliateFeedConnector

        return NotinoAffiliateFeedConnector()
    from app.connectors.legacy_scrapers import build_legacy_connector

    return build_legacy_connector(registration.connector_key)
