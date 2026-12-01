from app.api.phase0_baseline import _is_active_public_notino_offer


def test_only_active_promoted_public_storefront_offer_satisfies_notino_gate():
    assert _is_active_public_notino_offer({
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_public_storefront",
        "raw_source": "notino_public_storefront",
        "observed_at": "2026-12-01T05:00:00+00:00",
        "is_valid_offer": True,
    })


def test_legacy_cj_offer_does_not_satisfy_notino_gate():
    assert not _is_active_public_notino_offer({
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_authorized_cj_viv_xml_feed",
        "raw_source": "notino_authorized_cj_viv_xml_feed",
        "observed_at": "2026-12-01T05:00:00+00:00",
        "is_valid_offer": True,
    })


def test_inactive_or_unpromoted_public_observation_does_not_satisfy_notino_gate():
    base = {
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_public_storefront",
        "raw_source": "notino_public_storefront",
        "observed_at": "2026-12-01T05:00:00+00:00",
        "is_valid_offer": True,
    }
    inactive = {**base, "offer_status": "inactive"}
    pending = {**base, "ingestion_status": "pending"}
    assert not _is_active_public_notino_offer(inactive)
    assert not _is_active_public_notino_offer(pending)
    missing_observation = {**base, "observed_at": None}
    not_publishable = {**base, "is_valid_offer": False}
    wrong_raw_source = {**base, "raw_source": "authorized_cj_viv_xml_feed"}
    assert not _is_active_public_notino_offer(missing_observation)
    assert not _is_active_public_notino_offer(not_publishable)
    assert not _is_active_public_notino_offer(wrong_raw_source)

