import sys,pathlib,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from app.catalog.pending_rescue import propose
V=[{"id":"1","brand":"Dior","name":"Sauvage","concentration":"eau de toilette","size_ml":100},
   {"id":"2","brand":"Dior","name":"Sauvage","concentration":"eau de parfum","size_ml":100},
   {"id":"3","brand":"Azzaro","name":"The Most Wanted","concentration":"eau de parfum","size_ml":50}]
class T(unittest.TestCase):
 def test_unique(self): self.assertEqual(propose({"brand":"Christian Dior","name":"Sauvage EDT 100 ml man","concentration":"eau de toilette","size_ml":100},V)["variant_id"],"1")
 def test_concentration_conflict_blocks(self): self.assertEqual(propose({"brand":"Dior","name":"Sauvage","concentration":"parfum","size_ml":100},V)["status"],"pending")
 def test_ambiguous(self): self.assertEqual(propose({"brand":"Dior","name":"Sauvage"},V)["reason"],"ambiguous")
 def test_size_blocks(self): self.assertEqual(propose({"brand":"Azzaro","name":"The Most Wanted","concentration":"eau de parfum","size_ml":100},V)["status"],"pending")
 def test_brand_blocks(self): self.assertEqual(propose({"brand":"Armani","name":"Sauvage","concentration":"eau de toilette","size_ml":100},V)["status"],"pending")
if __name__=="__main__": unittest.main()
