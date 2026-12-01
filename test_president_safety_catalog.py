import json
import tempfile
import unittest
from pathlib import Path
from app.importers.president_safety_catalog import import_catalog, verify

class PresidentSafetyCatalogTest(unittest.TestCase):
    def test_guard_rejects_small_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            row={'sku':'A','upc':'1','product_title':'A','product_id':'P','wholesale_cost':1,'retail_price':2,'president_quantity_raw':1,'exported_at':'2026-12-01T00:00:00Z'}
            (p/'source.jsonl').write_text(json.dumps(row)+'\n')
            for n in ('missing.jsonl','partial.jsonl'):(p/n).write_text('')
            (p/'conflicts.json').write_text('[]')
            with self.assertRaisesRegex(ValueError,'complete-catalog guard'):
                import_catalog(p/'x.sqlite',p/'source.jsonl',p/'missing.jsonl',p/'partial.jsonl',p/'conflicts.json')

if __name__=='__main__': unittest.main()
