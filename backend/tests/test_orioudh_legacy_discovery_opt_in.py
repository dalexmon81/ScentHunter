from app.workers.postgres_worker import _legacy_discovery_enabled


def test_orioudh_legacy_discovery_is_disabled_by_default():
    assert not _legacy_discovery_enabled("orioudh", {})


def test_orioudh_legacy_discovery_requires_exact_explicit_opt_in():
    assert _legacy_discovery_enabled(
        "orioudh",
        {"SCENTHUNTER_ORIOUDH_LEGACY_DISCOVERY_ENABLED": "1"},
    )
    assert not _legacy_discovery_enabled(
        "orioudh",
        {"SCENTHUNTER_ORIOUDH_LEGACY_DISCOVERY_ENABLED": "true"},
    )


def test_other_legacy_retailers_keep_existing_discovery_behavior():
    assert _legacy_discovery_enabled("deloox-be", {})
    assert _legacy_discovery_enabled("sabina-es", {})
