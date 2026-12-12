import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.connectors.feed import ingest, sort_offers, parse_price, gs1_valid

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
GTIN = "4006381333931"  # solo fixture test, mai attaccato a varianti reali

CSV = f"""aw_product_id,product_name,brand,ean,search_price,currency,in_stock,aw_deep_link,delivery_cost
LB-1,Liquid Brun EDP 100ml,French Avenue,{GTIN},"33,20",EUR,1,https://track.example/lb,9.99
LB-1,Liquid Brun EDP 100ml,French Avenue,{GTIN},"32,90",EUR,1,https://track.example/lb,9.99
XX-2,No Currency,Brand,,10.00,,yes,https://shop.example/x,
XX-3,Bad GTIN,Brand,1234567890123,10.00,EUR,yes,https://shop.example/y,0
"""

XML = f"""<?xml version="1.0"?>
<rss xmlns:g="http://base.google.com/ns/1.0"><channel>
<item><g:id>HK-1</g:id><g:title>Hawas Kobra 100ml</g:title><g:brand>Rasasi</g:brand>
<g:gtin>{GTIN}</g:gtin><g:price>24.06 EUR</g:price><g:availability>in stock</g:availability>
<g:link>https://shop.example/hk</g:link></item>
</channel></rss>"""

JSON_API = """{"products":[{"id":"A1","title":"Azzaro EDP 50ml","brand":"Azzaro",
"ean":"%s","price":"37.98 EUR","availability":"in_stock",
"url":"https://shop.example/a","affiliate_url":"https://track.example/a",
"commission_rate":"5","updated_at":"%s"}]}"""


class FeedTest(unittest.TestCase):
    def test_csv_eu_price_dedupe_and_gates(self):
        r = ingest(CSV, fmt="csv", retailer_id="awin-x", captured_at=NOW)
        self.assertEqual(r["rows_read"], 4)
        self.assertEqual(len(r["offers"]), 3)               # dedupe LB-1
        lb = [o for o in r["offers"] if o["external_id"] == "LB-1"][0]
        self.assertEqual(lb["price"], "32.90")              # piu' fresca vince
        self.assertEqual(lb["gtin"], GTIN)
        self.assertTrue(lb["publishable"])
        reasons = {x["external_id"]: x["reasons"] for x in r["rejected"]}
        self.assertIn("currency_not_explicit_eur", reasons["XX-2"])
        bad = [o for o in r["offers"] if o["external_id"] == "XX-3"][0]
        self.assertIsNone(bad["gtin"])                      # GS1 invalido scartato

    def test_xml_google_feed(self):
        r = ingest(XML, fmt="xml", retailer_id="g-x", captured_at=NOW)
        o = r["publishable"][0]
        self.assertEqual((o["price"], o["currency"], o["availability"]),
                         ("24.06", "EUR", "in_stock"))
        self.assertEqual(r["with_gtin"], 1)

    def test_api_freshness_12h(self):
        fresh = (NOW - timedelta(hours=11)).isoformat()
        stale = (NOW - timedelta(hours=13)).isoformat()
        ok = ingest(JSON_API % (GTIN, fresh), fmt="json", retailer_id="api-x",
                    source="api", captured_at=NOW)
        self.assertEqual(len(ok["publishable"]), 1)
        self.assertTrue(ok["publishable"][0]["affiliate_declared"])
        old = ingest(JSON_API % (GTIN, stale), fmt="json", retailer_id="api-x",
                     source="api", captured_at=NOW)
        self.assertIn("stale_offer", old["rejected"][0]["reasons"])

    def test_feed_stale_24h(self):
        r = ingest(CSV, fmt="csv", retailer_id="awin-x",
                   captured_at=NOW - timedelta(hours=25))
        # captured_at vecchio rispetto a se stesso no: gate usa captured_at;
        # verifica diretta con now avanzato
        from app.connectors.feed import gate_reasons
        o = r["offers"][0]
        self.assertIn("stale_offer", gate_reasons(o, now=NOW))

    def test_commission_never_orders(self):
        offers = [
            {"price": "30.00", "shipping_cost": "0", "commission_rate": "3"},
            {"price": "29.00", "shipping_cost": "0", "commission_rate": "8"},
            {"price": "20.00", "shipping_cost": None, "commission_rate": "8"},
        ]
        ordered = sort_offers(offers)
        # totale noto prima (29 < 30), commissione ignorata; senza spedizione in coda
        self.assertEqual([o["price"] for o in ordered], ["29.00", "30.00", "20.00"])

    def test_price_parsing(self):
        self.assertEqual(parse_price("1.234,56 €")[0].__str__(), "1234.56")
        self.assertEqual(parse_price("33.20"), (parse_price("33.20")[0], None))
        self.assertTrue(gs1_valid(GTIN))
        self.assertFalse(gs1_valid("1234567890123"))


if __name__ == "__main__":
    unittest.main()
