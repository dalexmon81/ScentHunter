from app.api.phase0_baseline import _is_active_public_notino_offer


def test_only_active_promoted_public_storefront_offer_satisfies_notino_gate():
    assert _is_active_public_notino_offer({
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_public_storefront",
    })


def test_legacy_cj_offer_does_not_satisfy_notino_gate():
    assert not _is_active_public_notino_offer({
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_authorized_cj_viv_xml_feed",
    })


def test_inactive_or_unpromoted_public_observation_does_not_satisfy_notino_gate():
    base = {
        "offer_status": "active",
        "ingestion_status": "promoted",
        "source": "notino_public_storefront",
    }
    inactive = {**base, "offer_status": "inactive"}
    pending = {**base, "ingestion_status": "pending"}
    assert not _is_active_public_notino_offer(inactive)
    assert not _is_active_public_notino_offer(pending)
