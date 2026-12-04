from __future__ import annotations

import unittest

from app.connectors.registry import (
    CONNECTOR_REGISTRY,
    PersistenceStrategy,
    build_store_connector,
    resolve_connector_registration,
)


class ConnectorRegistryTests(unittest.TestCase):
    def test_required_retailers_have_explicit_connector_and_persistence_routes(self):
        expected = {
            "notino-fr": ("notino", PersistenceStrategy.NOTINO_FEED),
            "deloox-be": ("deloox", PersistenceStrategy.SHARED),
            "sabina-es": ("sabina", PersistenceStrategy.SHARED),
            "easycosmetic-de": ("easycosmetic", PersistenceStrategy.SHARED),
            "parfumzentrum-de": ("parfumzentrum", PersistenceStrategy.SHARED),
            "bplatz": ("bplatz", PersistenceStrategy.BPLATZ_PHASE2),
        }
        for slug, (connector_key, strategy) in expected.items():
            with self.subTest(store_slug=slug):
                registration = resolve_connector_registration(slug)
                self.assertEqual(registration.connector_key, connector_key)
                self.assertIs(registration.persistence_strategy, strategy)

    def test_existing_additional_legacy_store_registrations_are_preserved(self):
        for slug in ("orioudh", "parfumcity-nl", "perfumemarket"):
            with self.subTest(store_slug=slug):
                self.assertIs(
                    resolve_connector_registration(slug).persistence_strategy,
                    PersistenceStrategy.SHARED,
                )

    def test_unknown_or_non_exact_store_slug_fails_closed(self):
        for slug in ("", "Deloox-BE", "deloox", "notino-de", None):
            with self.subTest(store_slug=slug):
                with self.assertRaises(ValueError):
                    resolve_connector_registration(slug)

    def test_registry_is_read_only(self):
        with self.assertRaises(TypeError):
            CONNECTOR_REGISTRY["other"] = CONNECTOR_REGISTRY["bplatz"]

    def test_builds_the_existing_notino_connector_without_legacy_parser_fallback(self):
        connector = build_store_connector("notino-fr")
        self.assertEqual(connector.store_key, "notino")
        self.assertEqual(type(connector).__name__, "NotinoAffiliateFeedConnector")

    def test_builds_bplatz_through_its_existing_specific_parser_adapter(self):
        connector = build_store_connector("bplatz")
        self.assertEqual(connector.store_key, "bplatz")
        self.assertEqual(type(connector).__name__, "LegacyScraperConnector")


if __name__ == "__main__":
    unittest.main()
