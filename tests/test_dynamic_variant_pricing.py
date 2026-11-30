import json
import sqlite3
from decimal import Decimal

import pytest

from app.suppliers import dynamic_variant_pricing as d


class FakeClient:
    def __init__(self, variants):
        self.variants = {v["id"]: v for v in variants}

    def graphql(self, query, variables=None):
        variables = variables or {}
        if "nodes(ids:$ids)" in query:
            return {"nodes": [self.variants[i] for i in variables["ids"]]}
        if "productVariantsBulkUpdate" in query:
            changed = []
            for item in variables["variants"]:
                v = self.variants[item["id"]]
                v["price"] = item["price"]
                v["inventoryItem"]["unitCost"] = {"amount": item["inventoryItem"]["cost"], "currencyCode": "EUR"}
                changed.append(v)
            return {"productVariantsBulkUpdate": {"productVariants": changed, "userErrors": []}}
        raise AssertionError(query)


def variant(vid, sku, cost, product="gid://shopify/Product/1", components=None):
    return {
        "id": vid, "sku": sku, "price": "1.00", "requiresComponents": bool(components),
        "product": {"id": product},
        "inventoryItem": {"id": "inv-" + vid, "unitCost": None if cost is None else {"amount": str(cost), "currencyCode": "EUR"}},
        "productVariantComponents": {"nodes": components or []},
    }


def component(sku, cost, quantity=1):
    return {"quantity": quantity, "productVariant": {"id": "child-" + sku, "sku": sku, "inventoryItem": {"unitCost": {"amount": str(cost), "currencyCode": "EUR"}}}}


def test_inventory_and_native_bundle_costs_round_half_up():
    simple = variant("v1", "SIMPLE", "10.005")
    bundle = variant("v2", "BUNDLE", None, components=[component("A", "3.335", 2), component("B", "1.00")])
    a, _ = d._shopify_cost({"sku": "SIMPLE", "shopify_variant_id": "v1", "cost_source": "shopify_inventory_unit_cost"}, simple)
    b, proof = d._shopify_cost({"sku": "BUNDLE", "shopify_variant_id": "v2", "cost_source": "shopify_bundle_components"}, bundle)
    assert a == Decimal("10.01")
    assert b == Decimal("7.67")
    assert len(proof["components"]) == 2


def test_bundle_source_rejects_non_bundle():
    with pytest.raises(RuntimeError, match="native Shopify-bundel"):
        d._shopify_cost({"sku": "X", "shopify_variant_id": "v", "cost_source": "shopify_bundle_components"}, variant("v", "X", "1"))


def test_full_dynamic_run_updates_pim_and_shopify(tmp_path, monkeypatch):
    db = tmp_path / "supplier.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE products(sku TEXT PRIMARY KEY,cost_price REAL,sale_price REAL,source_title TEXT,raw_data_json TEXT,updated_at TEXT)")
        conn.execute("INSERT INTO products VALUES('SIMPLE',NULL,1,'Simple','{}','now')")
        conn.execute("INSERT INTO products VALUES('BUNDLE',NULL,1,'Bundle','{}','now')")
    monkeypatch.setattr(d, "supplier_database_path", lambda slug: db)
    def apply(_slug):
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE products SET sale_price=round(cost_price*1.41,2) WHERE cost_price IS NOT NULL")
        return {"updated": 2}
    monkeypatch.setattr(d, "apply_sales_prices", apply)
    d.init_dynamic_variant_pricing("supplier")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO dynamic_variant_pricing(sku,shopify_variant_id,cost_source,active,created_at,updated_at) VALUES('SIMPLE','v1','shopify_inventory_unit_cost',1,'now','now')")
        conn.execute("INSERT INTO dynamic_variant_pricing(sku,shopify_variant_id,cost_source,active,created_at,updated_at) VALUES('BUNDLE','v2','shopify_bundle_components',1,'now','now')")
    client = FakeClient([
        variant("v1", "SIMPLE", "10.00"),
        variant("v2", "BUNDLE", None, components=[component("A", "3.00", 2), component("B", "4.00")]),
    ])
    result = d.run_dynamic_variant_pricing("supplier", client)
    assert result["status"] == "green"
    assert result["prices_synced"] == 2
    assert result["native_bundles"] == ["BUNDLE"]
    assert client.variants["v1"]["price"] == "14.10"
    assert client.variants["v2"]["price"] == "14.10"
    second = d.run_dynamic_variant_pricing("supplier", client)
    assert second["prices_synced"] == 0
    assert second["prices_verified"] == 2
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT cost_price,sale_price FROM products WHERE sku='BUNDLE'").fetchone() == (10.0, 14.1)
