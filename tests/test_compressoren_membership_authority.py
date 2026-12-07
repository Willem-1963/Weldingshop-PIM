import importlib.util
import json
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

merchant = load("merchant_taxonomy", ROOT / "app/suppliers/merchant_taxonomy.py")
locks = load("category_locks", ROOT / "app/suppliers/category_locks.py")

class AuthorityTests(unittest.TestCase):
    def test_central_authority_is_idempotent_and_identity_guarded(self):
        conn = sqlite3.connect(":memory:")
        row = {
            "productId": "gid://shopify/Product/1",
            "variantId": "gid://shopify/ProductVariant/2",
            "sku": "SKU-1", "handle": "test", "vendor": "Merchant",
            "primaryRoute": "generatoren",
            "controlledTags": ["ws-tax-compressoren-generatoren-pompen", "cat-generatoren"],
            "merchantFields": {}, "authorityKind": "merchant",
            "sourceBinding": None, "evidence": ["exact readback"],
        }
        merchant.upsert_authority(conn, row, source_manifest_sha256="a" * 64,
                                  updated_at="2026-12-07T00:00:00Z")
        merchant.upsert_authority(conn, row, source_manifest_sha256="a" * 64,
                                  updated_at="2026-12-07T00:00:00Z")
        self.assertEqual(conn.execute(
            "select count(*) from merchant_managed_product_taxonomy").fetchone()[0], 1)
        got = merchant.authority_for_variant(
            conn, product_gid=row["productId"], variant_gid=row["variantId"], sku=row["sku"])
        self.assertEqual(got["controlled_tags"], row["controlledTags"])
        with self.assertRaises(ValueError):
            merchant.authority_for_variant(
                conn, product_gid=row["productId"], variant_gid=row["variantId"], sku="OTHER")

    def test_controlled_tag_contract_requires_dispositions(self):
        product = {"_raw_data": {"category_file_import": {
            "locked": True, "values": {},
            "controlled_tag_ownership": {
                "cat-generatoren": {"disposition": "desired"},
                "cat-motoren": {"disposition": "removed"},
            },
        }}}
        got = locks.locked_controlled_tag_ownership(product)
        self.assertEqual(set(got), {"cat-generatoren", "cat-motoren"})
        product["_raw_data"]["category_file_import"]["controlled_tag_ownership"]["bad"] = {"disposition": "maybe"}
        with self.assertRaises(ValueError):
            locks.locked_controlled_tag_ownership(product)

    def test_tag_merge_preserves_unrelated(self):
        controlled = {"root", "leaf-a", "leaf-b"}
        existing = ["vendor-x", "root", "leaf-b", "campaign"]
        desired = ["root", "leaf-a"]
        merged = [*(x for x in existing if x not in controlled), *desired]
        self.assertEqual(set(merged), {"vendor-x", "campaign", "root", "leaf-a"})

if __name__ == "__main__":
    unittest.main()
