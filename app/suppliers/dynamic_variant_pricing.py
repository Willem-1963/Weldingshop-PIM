from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.shopify.client import ShopifyClient
from app.suppliers.discounts import apply_sales_prices
from app.suppliers.hub import supplier_database_path, utc_now

MONEY = Decimal("0.01")
VARIANT_QUERY = """
query DynamicVariantPricing($ids:[ID!]!){
  nodes(ids:$ids){
    ... on ProductVariant{
      id sku price requiresComponents product{id}
      inventoryItem{id unitCost{amount currencyCode}}
      productVariantComponents(first:100){
        nodes{
          quantity
          productVariant{id sku inventoryItem{unitCost{amount currencyCode}}}
        }
      }
    }
  }
}
"""
UPDATE_MUTATION = """
mutation DynamicVariantPricingUpdate(
  $productId:ID!,$variants:[ProductVariantsBulkInput!]!
){
  productVariantsBulkUpdate(productId:$productId,variants:$variants){
    productVariants{id sku price inventoryItem{unitCost{amount currencyCode}}}
    userErrors{field message code}
  }
}
"""


def init_dynamic_variant_pricing(slug: str) -> None:
    with sqlite3.connect(supplier_database_path(slug)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dynamic_variant_pricing (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sku TEXT NOT NULL UNIQUE,
                shopify_variant_id TEXT NOT NULL UNIQUE,
                cost_source TEXT NOT NULL CHECK(
                    cost_source IN (
                        'pim_cost','shopify_inventory_unit_cost',
                        'shopify_bundle_components'
                    )
                ),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)


def list_dynamic_variant_pricing(slug: str, active_only: bool = True) -> list[dict[str, Any]]:
    init_dynamic_variant_pricing(slug)
    where = "WHERE d.active=1" if active_only else ""
    with sqlite3.connect(supplier_database_path(slug)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(f"""
            SELECT d.*,p.cost_price,p.sale_price,p.source_title
            FROM dynamic_variant_pricing d
            LEFT JOIN products p ON upper(p.sku)=upper(d.sku)
            {where}
            ORDER BY d.sku
        """)]


def _money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(MONEY, rounding=ROUND_HALF_UP)


def _variant_map(client: ShopifyClient, ids: list[str]) -> dict[str, dict[str, Any]]:
    data = client.graphql(VARIANT_QUERY, {"ids": ids})
    nodes = data.get("nodes") or []
    result = {str(node.get("id")): node for node in nodes if node}
    missing = sorted(set(ids) - set(result))
    if missing:
        raise RuntimeError(f"Shopify mist geconfigureerde varianten: {missing}")
    return result


def _shopify_cost(rule: dict[str, Any], variant: dict[str, Any]) -> tuple[Decimal | None, dict[str, Any]]:
    source = rule["cost_source"]
    if str(variant.get("sku") or "").strip().upper() != str(rule["sku"]).strip().upper():
        raise RuntimeError(
            f"SKU-identiteit wijkt af voor {rule['shopify_variant_id']}: "
            f"verwacht {rule['sku']}, Shopify geeft {variant.get('sku')}"
        )
    if source == "pim_cost":
        value = rule.get("cost_price")
        return (_money(value), {"source": source}) if value is not None and Decimal(str(value)) > 0 else (None, {"source": source, "reason": "missing_pim_cost"})
    if source == "shopify_inventory_unit_cost":
        unit_cost = ((variant.get("inventoryItem") or {}).get("unitCost") or {}).get("amount")
        return (_money(unit_cost), {"source": source}) if unit_cost is not None and Decimal(str(unit_cost)) > 0 else (None, {"source": source, "reason": "missing_shopify_unit_cost"})
    if not variant.get("requiresComponents"):
        raise RuntimeError(f"{rule['sku']} is niet als native Shopify-bundel gemarkeerd")
    components = ((variant.get("productVariantComponents") or {}).get("nodes") or [])
    if not components:
        raise RuntimeError(f"Native Shopify-bundel {rule['sku']} heeft geen componenten")
    total = Decimal("0")
    proof = []
    for component in components:
        child = component.get("productVariant") or {}
        amount = ((child.get("inventoryItem") or {}).get("unitCost") or {}).get("amount")
        quantity = int(component.get("quantity") or 0)
        if amount is None or Decimal(str(amount)) <= 0 or quantity <= 0:
            raise RuntimeError(f"Bundelcomponent zonder geldige kostprijs/hoeveelheid bij {rule['sku']}")
        total += Decimal(str(amount)) * quantity
        proof.append({"sku": child.get("sku"), "quantity": quantity, "unit_cost": str(_money(amount))})
    return _money(total), {"source": source, "components": proof}


def run_dynamic_variant_pricing(slug: str, client: ShopifyClient | None = None) -> dict[str, Any]:
    rules = list_dynamic_variant_pricing(slug)
    if not rules:
        return {"status": "green", "supplier": slug, "configured": 0, "updated": 0, "skipped": []}
    client = client or ShopifyClient.from_settings()
    variants = _variant_map(client, [rule["shopify_variant_id"] for rule in rules])
    refreshed = []
    skipped = []
    now = utc_now()
    db_path = supplier_database_path(slug)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        for rule in rules:
            variant = variants[rule["shopify_variant_id"]]
            cost, provenance = _shopify_cost(rule, variant)
            if cost is None:
                skipped.append({"sku": rule["sku"], **provenance})
                continue
            current = conn.execute("SELECT raw_data_json FROM products WHERE upper(sku)=upper(?)", (rule["sku"],)).fetchone()
            if not current:
                raise RuntimeError(f"PIM-product ontbreekt voor dynamische SKU {rule['sku']}")
            try:
                raw = json.loads(current["raw_data_json"] or "{}")
            except json.JSONDecodeError:
                raw = {}
            raw["dynamic_variant_pricing"] = {**provenance, "cost": f"{cost:.2f}", "refreshed_at": now}
            conn.execute(
                "UPDATE products SET cost_price=?,raw_data_json=?,updated_at=? WHERE upper(sku)=upper(?)",
                (float(cost), json.dumps(raw, ensure_ascii=False), now, rule["sku"]),
            )
            refreshed.append({"sku": rule["sku"], "cost": f"{cost:.2f}", **provenance})
        conn.commit()
    sales = apply_sales_prices(slug)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        products = {str(row["sku"]).upper(): dict(row) for row in conn.execute(
            "SELECT sku,cost_price,sale_price FROM products WHERE upper(sku) IN (%s)" % ",".join("?" * len(rules)),
            [str(rule["sku"]).upper() for rule in rules],
        )}
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    expected: dict[str, dict[str, str]] = {}
    for rule in rules:
        sku = str(rule["sku"]).upper()
        product = products.get(sku)
        if not product or product.get("cost_price") is None or product.get("sale_price") is None:
            if not any(item["sku"].upper() == sku for item in skipped):
                skipped.append({"sku": rule["sku"], "reason": "missing_calculated_price"})
            continue
        variant = variants[rule["shopify_variant_id"]]
        product_id = str((variant.get("product") or {}).get("id") or "")
        if not product_id:
            raise RuntimeError(f"Shopify-product ontbreekt bij {rule['sku']}")
        cost = _money(product["cost_price"])
        price = _money(product["sale_price"])
        expected[rule["shopify_variant_id"]] = {"sku": rule["sku"], "price": f"{price:.2f}", "cost": f"{cost:.2f}"}
        actual_price = _money(variant.get("price"))
        current_cost_value = ((variant.get("inventoryItem") or {}).get("unitCost") or {}).get("amount")
        actual_cost = _money(current_cost_value) if current_cost_value is not None else None
        if actual_price != price or actual_cost != cost:
            rows[product_id].append({
                "id": rule["shopify_variant_id"],
                "price": f"{price:.2f}",
                "inventoryItem": {"cost": f"{cost:.2f}"},
            })
    for product_id, inputs in rows.items():
        payload = client.graphql(UPDATE_MUTATION, {"productId": product_id, "variants": inputs}).get("productVariantsBulkUpdate") or {}
        errors = payload.get("userErrors") or []
        if errors:
            raise RuntimeError(f"Shopify-prijsupdate geweigerd voor {product_id}: {errors}")
    verified = _variant_map(client, list(expected)) if expected else {}
    for variant_id, wanted in expected.items():
        actual = verified[variant_id]
        actual_price = _money(actual.get("price"))
        actual_cost = _money(((actual.get("inventoryItem") or {}).get("unitCost") or {}).get("amount"))
        if actual_price != Decimal(wanted["price"]) or actual_cost != Decimal(wanted["cost"]):
            raise RuntimeError(f"Shopify-readback mislukt voor {wanted['sku']}")
    return {
        "status": "green",
        "supplier": slug,
        "configured": len(rules),
        "costs_refreshed": len(refreshed),
        "prices_synced": sum(len(items) for items in rows.values()),
        "prices_verified": len(expected),
        "native_bundles": [item["sku"] for item in refreshed if item.get("source") == "shopify_bundle_components"],
        "skipped": skipped,
        "sales_price_apply": sales,
        "items": [expected[key] for key in sorted(expected)],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--supplier", required=True)
    args = parser.parse_args()
    print(json.dumps(run_dynamic_variant_pricing(args.supplier), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
