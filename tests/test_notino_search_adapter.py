"""Contract tests for the Notino public storefront adapter."""

import json

from backend.scrapers.notino import scraper


def test_candidate_url_admission_preserves_market_and_rejects_navigation():
    assert scraper._allowed_url(
        "/dior/sauvage-eau-de-parfum/", "https://www.notino.fr"
    ) == "https://www.notino.fr/dior/sauvage-eau-de-parfum/"
    assert scraper._allowed_url(
        "/parfums/", "https://www.notino.fr"
    ) is None
    assert scraper._allowed_url(
        "https://example.com/dior/sauvage/", "https://www.notino.fr"
    ) is None


def test_product_parser_extracts_price_size_concentration_and_market_url():
    product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Sauvage Eau de Parfum 100 ml",
        "brand": {"@type": "Brand", "name": "Dior"},
        "sku": "SAUVAGE100",
        "gtin13": "3348901368247",
        "image": "https://cdn.notinoimg.com/dior/sauvage.jpg",
        "offers": {
            "@type": "Offer",
            "price": "99.90",
            "priceCurrency": "EUR",
            "availability": "https://schema.org/InStock",
        },
    }
    html = f"""
    <html><head><script type="application/ld+json">{json.dumps(product)}</script></head>
    <body><h1>Sauvage Eau de Parfum 100 ml</h1></body></html>
    """
    row = scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum/",
        html,
        "Dior Sauvage",
    )
    assert row is not None
    assert row["shop"] == "Notino"
    assert row["brand"] == "Dior"
    assert row["price_num"] == 99.90
    assert row["size_ml"] == 100
    assert row["concentration"] == "Eau de Parfum"
    assert row["sku"] == "SAUVAGE100"
    assert row["gtin"] == "3348901368247"
    assert row["currency_explicit"] is True
    assert row["available"] is True
    assert row["url"].startswith("https://www.notino.fr/")


def test_product_parser_identifies_all_five_concentration_classes_from_destination_url():
    cases = (
        ("eau-de-parfum", "Eau de Parfum"),
        ("eau-de-toilette", "Eau de Toilette"),
        ("eau-de-cologne", "Eau de Cologne"),
        ("parfum", "Parfum"),
        ("extrait-de-parfum", "Extrait"),
    )
    for slug, expected in cases:
        product = {
            "@type": "Product",
            "name": "Dior Sauvage 100 ml",
            "brand": {"name": "Dior"},
            "sku": "SKU-100",
            "gtin13": "3348901368247",
            "offers": {
                "@type": "Offer",
                "price": "89.90",
                "priceCurrency": "EUR",
                "availability": "https://schema.org/InStock",
            },
        }
        html = (
            '<script type="application/ld+json">'
            + json.dumps(product)
            + '</script><h1>Dior Sauvage 100 ml</h1>'
        )
        row = scraper._parse_product(
            f"https://www.notino.fr/dior/sauvage-{slug}/",
            html,
            "Dior Sauvage",
        )
        assert row is not None, slug
        assert row["concentration"] == expected, slug
        assert row["size_ml"] == 100, slug
        assert row["gtin"] == "3348901368247", slug
        assert row["sku"] == "SKU-100", slug


def test_product_parser_rejects_wrong_query_and_missing_price():
    wrong = {
        "@type": "Product",
        "name": "Blue Jeans Eau de Toilette 75 ml",
        "brand": {"name": "Versace"},
        "offers": {"price": "22.00", "priceCurrency": "EUR"},
    }
    html = f'<script type="application/ld+json">{json.dumps(wrong)}</script><h1>Blue Jeans Eau de Toilette 75 ml</h1>'
    assert scraper._parse_product(
        "https://www.notino.fr/versace/blue-jeans/", html, "Dior Sauvage"
    ) is None

    no_price = {**wrong, "name": "Sauvage Eau de Parfum 100 ml", "brand": {"name": "Dior"}, "offers": {}}
    no_price_html = f'<script type="application/ld+json">{json.dumps(no_price)}</script><h1>Sauvage Eau de Parfum 100 ml</h1>'
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage/", no_price_html, "Dior Sauvage"
    ) is None


def test_price_parser_handles_european_decimal_and_thousands_separators():
    assert scraper._price("99,90 €") == 99.90
    assert scraper._price("1.299,90 €") == 1299.90
    assert scraper._price("1,299.90 EUR") == 1299.90


def test_search_returns_verified_report_for_empty_query():
    report = scraper.search("  ")
    assert report["status"] == "success"
    assert report["verified"] is True
    assert report["results"] == []


def test_notino_live_search_is_france_only():
    assert scraper.MARKETS == (
        ("https://www.notino.fr", "fr-FR,fr;q=0.9,en;q=0.7"),
    )
    assert all("notino.de" not in base for base, _language in scraper.MARKETS)


def test_search_uses_direct_public_storefront_without_affiliate_feed(monkeypatch):
    public_offer = {
        "store": "notino", "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior", "price": "89,90 €", "price_num": 89.90,
        "size_ml": 100, "availability": "in_stock", "available": True,
        "currency": "EUR", "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/",
    }
    monkeypatch.setattr(
        scraper, "_search_public",
        lambda query: ([public_offer], {"candidate_count": 1, "direct": [{"status": 200}]}),
    )
    monkeypatch.setattr(
        scraper, "_search_apish",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("third-party provider must not run")),
    )

    report = scraper.search("Dior Sauvage Eau de Parfum")

    assert report["status"] == "success"
    assert report["verified"] is True
    assert report["details"]["source"] == "notino_public_storefront"
    assert report["results"][0]["price_num"] == 89.90
    assert report["results"][0]["currency"] == "EUR"
    assert report["results"][0]["available"] is True


def test_search_never_prefers_affiliate_feed_or_api_provider(monkeypatch):
    public_offer = {
        "store": "notino", "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior", "price": "89.90 €", "price_num": 89.90,
        "currency": "EUR", "size_ml": 100, "availability": "in_stock",
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/",
    }
    monkeypatch.setattr(scraper, "_search_public", lambda query: ([public_offer], {"candidate_count": 1}))
    monkeypatch.setattr(
        scraper, "_search_apish",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("API.SH must not run")),
    )

    report = scraper.search("Dior Sauvage Eau de Parfum")

    assert report["results"][0]["url"] == public_offer["url"]
    assert report["details"]["source"] == "notino_public_storefront"


def test_search_keeps_empty_public_result_unverified(monkeypatch):
    monkeypatch.setattr(scraper, "_search_public", lambda query: ([], {"candidate_count": 0, "direct": []}))
    monkeypatch.setattr(
        scraper, "_search_apish",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("API.SH must not run")),
    )

    report = scraper.search("Dior Sauvage")

    assert report["status"] == "unavailable"
    assert report["verified"] is False
    assert report["error"] == "notino_public_search_no_verified_offers"


def test_public_offer_normalisation_rejects_foreign_urls_and_missing_prices():
    valid = {
        "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior",
        "price": "89,90 €",
        "size_ml": 100,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/",
    }
    assert scraper._normalise_public_offer(
        {**valid, "url": "https://www.notino.de/dior/sauvage/"}, "Dior Sauvage"
    ) is None
    assert scraper._normalise_public_offer(
        {**valid, "price": ""}, "Dior Sauvage"
    ) is None


def test_reader_rejects_search_title_paired_with_unrelated_product_url(monkeypatch):
    html = """
    <html><head><title>Bioderma Pigmentbio H2O</title></head>
    <body>
      <h1>Bioderma Pigmentbio H2O Eau Micellaire 250 ml</h1>
      <div>10,96 €</div>
    </body></html>
    """

    class Response:
        text = html

    monkeypatch.setattr(scraper, "_request", lambda *args, **kwargs: Response())
    candidate = {
        "url": "https://www.notino.fr/bioderma/pigmentbio-h2o/p-16013446/",
        "name": "French Avenue Liquid Brun Limited Edition mixte",
        "card_text": "French Avenue Liquid Brun Limited Edition mixte 10,96 €",
        "price": "10,96 €",
        "size_ml": 250,
        "source": "reader-url-context",
    }

    assert scraper._reader_product(
        object(), candidate, "Liquid Brun", _allow_variants=False
    ) is None


def test_liquid_brun_discovery_adds_known_notino_product_url(monkeypatch):
    monkeypatch.setattr(scraper, "_search_urls", lambda query: [])
    monkeypatch.setattr(scraper, "_request", lambda *args, **kwargs: (_ for _ in ()).throw(
        scraper.requests.RequestException("blocked")
    ))
    candidates, diagnostics = scraper._discover("Liquid Brun 100 ml", scraper._new_session())
    seeded = [
        item for item in candidates
        if item["url"] == "https://www.notino.fr/french-avenue/liquid-brun-eau-de-parfum-mixte/p-16289640/"
    ]
    assert seeded
    assert diagnostics["known_product_seed"] == seeded[0]["url"]



def test_reader_context_candidate_never_falls_back_to_unverified_search_card(monkeypatch):
    candidate = {
        "url": "https://www.notino.fr/bioderma/pigmentbio-h2o/p-16013446/",
        "name": "French Avenue Liquid Brun Limited Edition mixte",
        "card_text": "French Avenue Liquid Brun Limited Edition mixte 10,96 €",
        "price": "10,96 €",
        "size_ml": 250,
        "source": "reader-url-context",
    }

    class Session:
        def close(self):
            pass

    monkeypatch.setattr(scraper, "_new_session", lambda: Session())
    monkeypatch.setattr(scraper, "_reader_product", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        scraper, "_card_result",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("unverified search card must not be accepted")
        ),
    )

    assert scraper._enrich_one(candidate, "Liquid Brun") is None



def test_known_product_seed_requires_product_page_verification(monkeypatch):
    candidate = {
        "url": "https://www.notino.fr/french-avenue/liquid-brun-eau-de-parfum-mixte/p-16289640/",
        "name": "French Avenue Liquid Brun mixte",
        "card_text": "French Avenue Liquid Brun mixte 4,99 €",
        "price": "4,99 â‚¬",
        "size_ml": 100,
        "source": "known-product-url",
    }

    class Session:
        def close(self):
            pass

    sentinel = {"price": "89,90€", "price_num": 89.90}
    monkeypatch.setattr(scraper, "_new_session", lambda: Session())
    monkeypatch.setattr(scraper, "_reader_product", lambda *args, **kwargs: sentinel)
    monkeypatch.setattr(
        scraper, "_card_result",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("seeded Notino URL must not fall back to an unverified card price")
        ),
    )

    assert scraper._enrich_one(candidate, "Liquid Brun") is sentinel


def test_product_parser_does_not_borrow_related_product_price_or_size():
    product = {
        "@type": "Product",
        "name": "Sauvage Eau de Parfum",
        "brand": {"name": "Dior"},
        "offers": {},
    }
    html = f"""
    <script type="application/ld+json">{json.dumps(product)}</script>
    <h1>Sauvage Eau de Parfum</h1>
    <section class="related-products">
      <div>Blue Jeans Eau de Toilette 75 ml 19,90 € En stock</div>
    </section>
    """
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum/",
        html,
        "Dior Sauvage",
    ) is None


def test_apish_search_skips_without_key(monkeypatch):
    monkeypatch.delenv("APISH_API_KEY", raising=False)
    rows, diagnostics = scraper._search_apish("Dior Sauvage")
    assert rows == []
    assert diagnostics["configured"] is False
    assert diagnostics["reason"] == "missing_api_key"


def test_apish_search_uses_search_and_product_detail_and_maps_eur_variant(monkeypatch):
    monkeypatch.setenv("APISH_API_KEY", "test-secret")
    calls = []

    class Response:
        def __init__(self, payload):
            self.payload = payload
        def raise_for_status(self):
            return None
        def json(self):
            return self.payload

    def fake_get(url, params, headers, timeout):
        calls.append((url, params, headers, timeout))
        assert headers["x-api-key"] == "test-secret"
        if url.endswith("/search"):
            return Response({"credits_used": 1, "items": [{
                "id": "15676518", "brand": "DIOR", "name": "Sauvage",
                "annotation": "Eau de Parfum pour hommes",
                "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
            }]})
        return Response({
            "credits_used": 1, "is_perfume": True, "brand": "DIOR",
            "name": "Sauvage", "annotation": "Eau de Parfum pour hommes",
            "variants": [{
                "id": "15676518", "size": "100 ml",
                "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
                "price": {"value": 89.9, "currency": "EUR"},
                "in_stock": True, "ean": "3348901368247",
            }],
        })

    monkeypatch.setattr(scraper.requests, "get", fake_get)
    rows, diagnostics = scraper._search_apish("Dior Sauvage Eau de Parfum 100 ml")
    assert len(calls) == 2
    assert diagnostics["credits_used_reported"] == 2
    assert len(rows) == 1
    assert rows[0]["price_num"] == 89.9
    assert rows[0]["size_ml"] == 100
    assert rows[0]["currency"] == "EUR"
    assert rows[0]["available"] is True
    assert rows[0]["offer_source"] == "api_sh_notino"


def test_apish_search_rejects_non_perfume_results(monkeypatch):
    monkeypatch.setenv("APISH_API_KEY", "test-secret")

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"items": [{
                "id": "123456", "brand": "DIOR", "name": "Sauvage Shampoo",
                "annotation": "Hydrating Shampoo 250 ml",
                "url": "https://www.notino.fr/dior/sauvage-shampoo/p-123456/",
            }]}

    monkeypatch.setattr(scraper.requests, "get", lambda *args, **kwargs: Response())
    rows, diagnostics = scraper._search_apish("Dior Sauvage")
    assert rows == []
    assert diagnostics["product_calls"] == 0


def test_search_never_uses_api_sh_even_when_configured(monkeypatch):
    raw_offer = {
        "name": "Dior Sauvage Eau de Parfum 100 ml", "brand": "Dior",
        "price": "89.90 €", "price_num": 89.9, "currency": "EUR",
        "size_ml": 100, "availability": "in_stock", "available": True,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
    }
    monkeypatch.setattr(scraper, "_search_apish", lambda query: ([raw_offer], {"provider": "api_sh"}))
    monkeypatch.setattr(scraper, "_search_public", lambda query: ([raw_offer], {"candidate_count": 1}))
    report = scraper.search("Dior Sauvage Eau de Parfum 100 ml")
    assert report["status"] == "success"
    assert report["details"]["source"] == "notino_public_storefront"
    assert report["results"][0]["offer_source"] == "notino_public_storefront"


def test_public_search_rejects_french_aftershave_titles():
    # Regression: a live Notino.fr smoke result exposed an aftershave balm
    # as a perfume match because the French product label was not blocked.
    assert scraper._has_non_perfume_marker(
        "DIOR Sauvage baume apres-rasage parfume - apaise et hydrate"
    )
    assert scraper._candidate_from_evidence(
        "https://www.notino.fr/dior/sauvage-baume-apres-rasage-parfume/p-16111226/",
        "DIOR Sauvage baume apres-rasage parfume - apaise et hydrate",
        "60,50 €",
        "Dior Sauvage Eau de Parfum",
        "regression-test",
    ) is None


def test_explicit_query_concentration_must_match_destination_url():
    query = "Dior Sauvage Eau de Parfum"
    assert scraper._query_matches_name(
        "DIOR Sauvage pour homme", query,
        evidence="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    )
    assert not scraper._query_matches_name(
        "DIOR Sauvage pour homme", query,
        evidence="https://www.notino.fr/dior/sauvage-eau-de-toilette/p-123456/",
    )
    assert not scraper._query_matches_name(
        "DIOR Sauvage pour homme", query,
        evidence="https://www.notino.fr/dior/sauvage/p-123456/",
    )


def test_public_offer_rejects_concentration_mismatch_in_url():
    offer = {
        "name": "DIOR Sauvage pour homme",
        "brand": "Dior",
        "price": "63.00 €",
        "size_ml": 200,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-toilette-pour-homme/p-513974/",
    }
    assert scraper._normalise_public_offer(
        offer, "Dior Sauvage Eau de Parfum"
    ) is None


def test_product_parser_rejects_concentration_mismatch_from_page_slug():
    product = {
        "@type": "Product",
        "name": "Sauvage pour homme",
        "brand": {"name": "Dior"},
        "offers": {"price": "63.00", "priceCurrency": "EUR"},
    }
    html = (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        "<h1>Sauvage pour homme</h1>"
    )
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-toilette-pour-homme/p-513974/",
        html,
        "Dior Sauvage Eau de Parfum",
    ) is None


def test_product_parser_accepts_matching_concentration_from_page_slug():
    product = {
        "@type": "Product",
        "name": "Sauvage pour homme 100 ml",
        "brand": {"name": "Dior"},
        "offers": {"price": "89.90", "priceCurrency": "EUR"},
    }
    html = (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        "<h1>Sauvage pour homme</h1>"
    )
    row = scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum-pour-homme/p-15676582/",
        html,
        "Dior Sauvage Eau de Parfum",
    )
    assert row is not None
    assert row["url"].endswith("p-15676582/")


def test_generic_parfum_concentration_is_distinct_from_eau_de_parfum():
    assert scraper._query_matches_name(
        "Dior Sauvage Parfum",
        "Dior Sauvage Parfum",
        evidence="https://www.notino.fr/dior/sauvage-parfum/p-123456/",
    )
    assert not scraper._query_matches_name(
        "Dior Sauvage Eau de Parfum",
        "Dior Sauvage Parfum",
        evidence="https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    )


def test_parfum_d_empire_name_is_not_mistaken_for_concentration():
    assert scraper._query_matches_name(
        "Parfum d'Empire Eau de Parfum",
        "Parfum d'Empire Eau de Parfum",
        evidence="https://www.notino.fr/parfum-d-empire/eau-de-parfum/p-123456/",
    )


def test_reader_product_uses_destination_url_when_heading_omits_concentration(monkeypatch):
    product = {
        "@type": "Product",
        "name": "Sauvage pour homme",
        "brand": {"name": "Dior"},
        "offers": {"price": "89.90", "priceCurrency": "EUR"},
    }
    html = (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        "<h1>Sauvage pour homme 100 ml</h1>"
    )

    class Response:
        text = html

    monkeypatch.setattr(scraper, "_request", lambda *args, **kwargs: Response())
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum-pour-homme/p-15676582/"
    candidate = {
        "url": url,
        "name": "Dior Sauvage",
        "card_text": "Dior Sauvage",
        "source": "known-product-url",
    }
    row = scraper._reader_product(
        object(), candidate, "Dior Sauvage Eau de Parfum", _allow_variants=False
    )
    assert row is not None
    assert row["url"] == url
    normalized = scraper._normalise_public_offer(
        row, "Dior Sauvage Eau de Parfum 100 ml"
    )
    assert normalized is not None
    assert normalized["size_ml"] == 100
    assert normalized["concentration"] == "Eau de Parfum"


def test_public_offer_rejects_price_without_specific_bottle_size():
    offer = {
        "name": "Dior Sauvage Eau de Parfum",
        "brand": "Dior",
        "price": "89.90 €",
        "size_ml": None,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    }
    assert scraper._normalise_public_offer(
        offer, "Dior Sauvage Eau de Parfum"
    ) is None


def test_public_offer_rejects_explicit_size_conflict():
    offer = {
        "name": "Dior Sauvage Eau de Parfum 100 ml",
        "brand": "Dior",
        "price": "89.90 €",
        "size_ml": 100,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    }
    assert scraper._normalise_public_offer(
        offer, "Dior Sauvage Eau de Parfum 50 ml"
    ) is None


def test_reader_product_does_not_infer_size_from_multiple_variant_options(monkeypatch):
    product = {
        "@type": "Product",
        "name": "Sauvage pour homme",
        "brand": {"name": "Dior"},
        "offers": {"price": "89.90", "priceCurrency": "EUR"},
    }
    html = (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        "<h1>Sauvage pour homme</h1><div>50 ml 100 ml</div>"
    )

    class Response:
        text = html

    monkeypatch.setattr(scraper, "_request", lambda *args, **kwargs: Response())
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum-pour-homme/p-15676582/"
    candidate = {"url": url, "name": "Dior Sauvage", "source": "known-product-url"}
    row = scraper._reader_product(
        object(), candidate, "Dior Sauvage Eau de Parfum", _allow_variants=False
    )
    assert row is not None
    assert row["size_ml"] is None
    assert scraper._normalise_public_offer(
        row, "Dior Sauvage Eau de Parfum"
    ) is None


def test_destination_url_identifies_all_supported_concentration_classes():
    cases = [
        ("Eau de Parfum", "eau-de-parfum", "Eau de Parfum"),
        ("Eau de Toilette", "eau-de-toilette", "Eau de Toilette"),
        ("Eau de Cologne", "eau-de-cologne", "Eau de Cologne"),
        ("Parfum", "parfum", "Parfum"),
        ("Extrait", "extrait-de-parfum", "Extrait"),
    ]
    for requested, slug, expected in cases:
        url = f"https://www.notino.fr/dior/sauvage-{slug}/p-123456/"
        assert scraper._query_matches_name(
            "Dior Sauvage pour homme", f"Dior Sauvage {requested}", evidence=url
        )
        assert scraper._extract_concentration(url) == expected


def test_destination_url_rejects_each_conflicting_concentration_class():
    cases = [
        ("Eau de Parfum", "eau-de-toilette"),
        ("Eau de Toilette", "eau-de-cologne"),
        ("Eau de Cologne", "eau-de-parfum"),
        ("Parfum", "eau-de-parfum"),
        ("Extrait", "parfum"),
    ]
    for requested, actual_slug in cases:
        url = f"https://www.notino.fr/dior/sauvage-{actual_slug}/p-123456/"
        assert not scraper._query_matches_name(
            "Dior Sauvage pour homme", f"Dior Sauvage {requested}", evidence=url
        )


def test_public_offer_uses_url_concentration_and_keeps_exact_size_variant():
    item = {
        "name": "Dior Sauvage pour homme",
        "brand": "Dior",
        "price_num": 89.90,
        "size_ml": 100,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    }
    normalized = scraper._normalise_public_offer(
        item, "Dior Sauvage Eau de Parfum 100 ml"
    )
    assert normalized is not None
    assert normalized["size_ml"] == 100
    assert normalized["concentration"] == "Eau de Parfum"
    assert scraper._normalise_public_offer(
        {**item, "size_ml": 50}, "Dior Sauvage Eau de Parfum 100 ml"
    ) is None


def test_public_offer_rejects_missing_concentration_evidence():
    item = {
        "name": "Dior Sauvage pour homme",
        "brand": "Dior",
        "price_num": 89.90,
        "size_ml": 100,
        "url": "https://www.notino.fr/dior/sauvage/p-123456/",
    }
    assert scraper._normalise_public_offer(
        item, "Dior Sauvage Eau de Parfum 100 ml"
    ) is None


def test_incomplete_page_title_can_use_url_concentration_but_not_missing_size():
    html = (
        '<h1>Dior Sauvage pour homme</h1>'
        '<meta property="product:price:amount" content="89.90">'
        '<meta property="product:price:currency" content="EUR">'
    )
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/"
    row = scraper._parse_product(url, html, "Dior Sauvage Eau de Parfum")
    # Identity and concentration can be verified, but a page-wide price
    # without a bottle size must not become a variant-level offer.
    assert row is not None
    assert row["concentration"] == "Eau de Parfum"
    assert row["size_ml"] is None
    assert scraper._normalise_public_offer(
        {**row, "price_num": row["price_num"]}, "Dior Sauvage Eau de Parfum"
    ) is None


def test_capacity_parser_converts_units_and_rejects_multiple_sizes():
    assert scraper._extract_unique_size("Flacon 5 cl") == 50
    assert scraper._extract_unique_size("Flacon 50 ml") == 50
    assert scraper._extract_unique_size("Choisir 50 ml ou 100 ml") is None
    assert scraper._extract_unique_size("Choisir 1.7 fl oz ou 3.4 fl oz") is None


def test_public_offer_does_not_merge_distinct_capacity_variants():
    base = {
        "name": "Dior Sauvage Eau de Parfum",
        "brand": "Dior",
        "price_num": 89.90,
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    }
    fifty = scraper._normalise_public_offer(
        {**base, "size_ml": 50}, "Dior Sauvage Eau de Parfum 50 ml"
    )
    hundred = scraper._normalise_public_offer(
        {**base, "size_ml": 100}, "Dior Sauvage Eau de Parfum 100 ml"
    )
    assert fifty is not None and fifty["size_ml"] == 50
    assert hundred is not None and hundred["size_ml"] == 100
    assert scraper._normalise_public_offer(
        {**base, "size_ml": 50}, "Dior Sauvage Eau de Parfum 100 ml"
    ) is None


def test_clean_name_removes_notino_variant_count_and_campaign_suffix():
    raw = (
        "Yves Saint Laurent Y rechargeable pour homme 4 variantes de 63,40€ "
        "La reduction s’applique a une selection de variantes du produit. "
        "Code de reduction cyber"
    )
    assert scraper._clean_name(raw) == "Yves Saint Laurent Y rechargeable pour homme"


def test_missing_notino_brand_is_recovered_from_product_url_path():
    assert scraper._brand_from_product_url(
        "https://www.notino.fr/yves-saint-laurent/y-eau-de-parfum-pour-homme/p-15775664/"
    ) == "Yves Saint Laurent"
    item = {
        "name": "Yves Saint Laurent Y rechargeable pour homme",
        "price_num": 63.40,
        "size_ml": 60,
        "url": "https://www.notino.fr/yves-saint-laurent/y-eau-de-parfum-pour-homme/p-15775664/",
    }
    normalized = scraper._normalise_public_offer(
        item, "Yves Saint Laurent Y Eau de Parfum"
    )
    assert normalized is not None
    assert normalized["brand"] == "Yves Saint Laurent"

def test_product_parser_does_not_infer_brand_from_url_when_title_disagrees():
    product = {
        "@type": "Product",
        "name": "Sauvage Eau de Parfum 100 ml",
        "offers": {
            "@type": "Offer",
            "price": "89.90",
            "priceCurrency": "EUR",
            "availability": "https://schema.org/InStock",
        },
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps(product)
        + '</script><h1>Sauvage Eau de Parfum 100 ml</h1>'
    )
    assert scraper._parse_product(
        "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
        html,
        "Dior Sauvage Eau de Parfum",
    ) is None


def test_reader_product_prefers_destination_url_over_unrelated_page_concentration(monkeypatch):
    product = {
        "@type": "Product",
        "name": "Sauvage pour homme 100 ml",
        "brand": {"name": "Dior"},
        "offers": {"price": "89.90", "priceCurrency": "EUR"},
    }
    html = (
        f'<script type="application/ld+json">{json.dumps(product)}</script>'
        "<h1>Sauvage pour homme 100 ml</h1>"
        "<section>Découvrez aussi Eau de Cologne dans nos recommandations.</section>"
    )

    class Response:
        text = html

    monkeypatch.setattr(scraper, "_request", lambda *args, **kwargs: Response())
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum-pour-homme/p-15676582/"
    candidate = {
        "url": url,
        "name": "Dior Sauvage",
        "card_text": "Dior Sauvage",
        "source": "known-product-url",
    }
    row = scraper._reader_product(
        object(), candidate, "Dior Sauvage Eau de Parfum", _allow_variants=False
    )
    assert row is not None
    assert row["concentration"] == "Eau de Parfum"
    normalized = scraper._normalise_public_offer(
        row, "Dior Sauvage Eau de Parfum 100 ml"
    )
    assert normalized is not None
    assert normalized["concentration"] == "Eau de Parfum"

def test_apish_smoke_call_cap_limits_provider_to_one_search_and_one_detail(monkeypatch):
    monkeypatch.setenv("APISH_API_KEY", "test-secret")
    calls = []

    class Response:
        def __init__(self, payload):
            self.payload = payload
        def raise_for_status(self):
            return None
        def json(self):
            return self.payload

    def fake_get(url, params, headers, timeout):
        calls.append((url, params))
        if url.endswith("/search"):
            return Response({"items": [
                {"id": "15676518", "brand": "DIOR", "name": "Sauvage",
                 "annotation": "Eau de Parfum",
                 "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/"},
                {"id": "15676519", "brand": "DIOR", "name": "Sauvage",
                 "annotation": "Eau de Parfum",
                 "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676519/"},
            ]})
        return Response({
            "is_perfume": True, "brand": "DIOR", "name": "Sauvage",
            "annotation": "Eau de Parfum",
            "variants": [{
                "id": "15676518", "size": "100 ml",
                "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-15676518/",
                "price": {"value": 89.9, "currency": "EUR"}, "in_stock": True,
            }],
        })

    monkeypatch.setattr(scraper.requests, "get", fake_get)
    rows, diagnostics = scraper._search_apish(
        "Dior Sauvage Eau de Parfum", max_product_details=1
    )
    assert len(calls) == 2
    assert calls[0][0].endswith("/search")
    assert calls[1][0].endswith("/product")
    assert diagnostics["search_calls"] == 1
    assert diagnostics["product_calls"] == 1
    assert len(rows) == 1


def test_destination_url_concentration_overrides_unrelated_reader_page_labels():
    url = "https://www.notino.fr/dior/sauvage-eau-de-parfum-pour-homme/p-15676582/"
    assert scraper._query_matches_name(
        "Dior Sauvage pour homme",
        "Dior Sauvage Eau de Parfum",
        evidence=(url, "Découvrez aussi Eau de Cologne et Eau de Toilette."),
    )
    assert not scraper._query_matches_name(
        "Dior Sauvage pour homme",
        "Dior Sauvage Eau de Toilette",
        evidence=(url, "Découvrez aussi Eau de Toilette."),
    )


def test_normalised_offer_concentration_comes_from_destination_url_not_page_annotation():
    item = {
        "name": "Dior Sauvage pour homme",
        "brand": "Dior",
        "price_num": 89.90,
        "size_ml": 100,
        "concentration": "Eau de Cologne",
        "annotation": "Découvrez aussi Eau de Toilette",
        "url": "https://www.notino.fr/dior/sauvage-eau-de-parfum/p-123456/",
    }
    normalized = scraper._normalise_public_offer(
        item, "Dior Sauvage Eau de Parfum 100 ml"
    )
    assert normalized is not None
    assert normalized["concentration"] == "Eau de Parfum"
