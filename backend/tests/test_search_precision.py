"""Ricerca precisa: Hugo Boss non deve allargarsi a risultati estranei."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.search.search_precision import parse_query, rank_results, suggest

CATALOG = [
    {"brand": "Hugo Boss", "name": "Boss Bottled", "concentration": "Eau de Toilette", "size_ml": 100},
    {"brand": "Hugo Boss", "name": "Boss Bottled Infinite", "concentration": "Eau de Parfum", "size_ml": 100},
    {"brand": "Hugo Boss", "name": "The Scent", "concentration": "Eau de Toilette", "size_ml": 50},
    {"brand": "BOSS", "name": "Bottled Elixir", "concentration": "Parfum", "size_ml": 50},
    # Estranei che la substring attuale pescava:
    {"brand": "Altro", "name": "Hugo Boss Style", "concentration": "Eau de Toilette", "size_ml": 100},
    {"brand": "Bossy", "name": "Hugo Nights", "concentration": "Eau de Parfum", "size_ml": 100},
    {"brand": "Dior", "name": "Sauvage", "concentration": "Eau de Parfum", "size_ml": 100},
    {"brand": "Christian Dior", "name": "Diorama", "concentration": "Eau de Toilette", "size_ml": 100},
    {"brand": "Azzaro", "name": "The Most Wanted Intense", "concentration": "Eau de Parfum", "size_ml": 100},
    {"brand": "Azzaro", "name": "The Most Wanted", "concentration": "Eau de Parfum", "size_ml": 50},
    {"brand": "French Avenue", "name": "Liquid Brun", "concentration": "Eau de Parfum",
     "formats": [{"size_ml": 100}]},
]


def names(query, **kw):
    return [r["name"] for r in rank_results(query, CATALOG, **kw)]


class SearchPrecisionTest(unittest.TestCase):
    def test_hugo_boss_brand_only_no_estranei(self):
        self.assertEqual(
            names("Hugo Boss"),
            ["Bottled Elixir", "Boss Bottled", "The Scent", "Boss Bottled Infinite"])

    def test_hugo_boss_bottled(self):
        self.assertEqual(names("Hugo Boss Bottled"),
                         ["Bottled Elixir", "Boss Bottled", "Boss Bottled Infinite"])

    def test_alias_boss_bottled(self):
        self.assertIn("Bottled Elixir", names("Boss Bottled"))

    def test_substring_never_matches(self):
        self.assertNotIn("Hugo Nights", names("boss"))
        self.assertNotIn("Diorama", names("dior sauvage"))

    def test_multi_token_all_or_nothing(self):
        self.assertEqual(names("Liquid Brun"), ["Liquid Brun"])
        self.assertEqual(names("Liquid Azzaro"), [])

    def test_concentration_and_size_are_hard_selectors(self):
        self.assertEqual(names("Hugo Boss Bottled edt 100ml"), ["Boss Bottled"])
        self.assertEqual(names("Liquid Brun 100"), ["Liquid Brun"])
        self.assertEqual(names("Liquid Brun 50"), [])

    def test_intense_is_identity(self):
        self.assertEqual(names("Azzaro Most Wanted Intense"),
                         ["The Most Wanted Intense"])

    def test_exact_name_ranks_first(self):
        self.assertEqual(names("Azzaro The Most Wanted")[0], "The Most Wanted")

    def test_descriptors_ignored_but_alone_empty(self):
        self.assertEqual(names("Liquid Brun spray vaporisateur"), ["Liquid Brun"])
        self.assertEqual(names("spray"), [])
        self.assertEqual(names(""), [])

    def test_prefix_only_when_explicit(self):
        self.assertEqual(names("Hugo Boss Bott"), [])
        self.assertIn("Boss Bottled", names("Hugo Boss Bott", allow_prefix=True))

    def test_parse_query(self):
        parsed = parse_query("hugo boss bottled eau de toilette 100 ml")
        self.assertEqual(parsed["brand"], "hugo boss")
        self.assertEqual(parsed["name_tokens"], ["bottled"])
        self.assertEqual(parsed["concentration"], "eau de toilette")
        self.assertEqual(parsed["size_ml"], 100)

    def test_suggest_only_typo(self):
        self.assertEqual(suggest("sauvge", ["sauvage", "bottled"]), ["sauvage"])
        self.assertEqual(suggest("boss", ["bottled"]), [])


if __name__ == "__main__":
    unittest.main()
