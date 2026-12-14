"""Apex/www offer URLs and the variant x retailer coverage matrix."""
from app.search.catalog import _offer_url_valid


def test_apex_url_matches_www_store_domain():
    # Easycosmetic EDP Intense 100 ml was promoted from an apex URL and
    # then hidden by the www store domain (2026-12-11).
    assert _offer_url_valid(
        "https://easycosmetic.de/azzaro/the-most-wanted/"
        "azzaro-the-most-wanted-edp-intense-vapo-100ml.aspx?variant=71859",
        "www.easycosmetic.de",
    )


def test_www_url_matches_apex_store_domain():
    assert _offer_url_valid(
        "https://www.easycosmetic.de/azzaro/x.aspx", "easycosmetic.de")


def test_other_hosts_still_rejected():
    assert not _offer_url_valid(
        "https://evil-easycosmetic.de/x", "www.easycosmetic.de")
    assert not _offer_url_valid(
        "https://easycosmetic.de.evil.example/x", "www.easycosmetic.de")
