"""Exact merchant-owned taxonomy authority for products without a safe supplier lock.

This module owns only source identity and merchant taxonomy.  It never writes
price, inventory, status, publication, media, handles, themes, menus or XCloud.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS merchant_managed_product_taxonomy(
  product_gid TEXT NOT NULL,
  variant_gid TEXT NOT NULL PRIMARY KEY,
  sku TEXT NOT NULL,
  shopify_handle TEXT NOT NULL,
  vendor TEXT NOT NULL,
  primary_route TEXT NOT NULL,
  controlled_tags_json TEXT NOT NULL,
  merchant_fields_json TEXT NOT NULL,
  authority_kind TEXT NOT NULL,
  source_binding_json TEXT,
  evidence_json TEXT NOT NULL,
  source_manifest_sha256 TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(sku,variant_gid)
);
CREATE INDEX IF NOT EXISTS idx_mmpt_product
  ON merchant_managed_product_taxonomy(product_gid);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _text(value: Any, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} is required")
    return normalized


def _json(value: Any, label: str) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"))
        json.loads(encoded)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not JSON-safe") from exc
    return encoded


def upsert_authority(conn: sqlite3.Connection, record: dict[str, Any],
                     *, source_manifest_sha256: str,
                     updated_at: str | None = None) -> None:
    init_schema(conn)
    product_gid = _text(record.get("productId"), "productId")
    variant_gid = _text(record.get("variantId"), "variantId")
    if not product_gid.startswith("gid://shopify/Product/"):
        raise ValueError("Invalid Shopify product GID")
    if not variant_gid.startswith("gid://shopify/ProductVariant/"):
        raise ValueError("Invalid Shopify variant GID")
    controlled = record.get("controlledTags")
    if not isinstance(controlled, list) or len(set(controlled)) != 2:
        raise ValueError("Authority requires root plus exactly one leaf tag")
    conn.execute(
        """INSERT INTO merchant_managed_product_taxonomy VALUES(
             ?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(variant_gid) DO UPDATE SET
             product_gid=excluded.product_gid,sku=excluded.sku,
             shopify_handle=excluded.shopify_handle,vendor=excluded.vendor,
             primary_route=excluded.primary_route,
             controlled_tags_json=excluded.controlled_tags_json,
             merchant_fields_json=excluded.merchant_fields_json,
             authority_kind=excluded.authority_kind,
             source_binding_json=excluded.source_binding_json,
             evidence_json=excluded.evidence_json,
             source_manifest_sha256=excluded.source_manifest_sha256,
             updated_at=excluded.updated_at""",
        (product_gid, variant_gid, _text(record.get("sku"), "sku"),
         _text(record.get("handle"), "handle"),
         _text(record.get("vendor"), "vendor"),
         _text(record.get("primaryRoute"), "primaryRoute"),
         _json(controlled, "controlledTags"),
         _json(record.get("merchantFields") or {}, "merchantFields"),
         _text(record.get("authorityKind"), "authorityKind"),
         _json(record.get("sourceBinding"), "sourceBinding"),
         _json(record.get("evidence") or [], "evidence"),
         _text(source_manifest_sha256, "source_manifest_sha256"),
         updated_at or datetime.now(timezone.utc).isoformat()),
    )


def authority_for_variant(conn: sqlite3.Connection, *, product_gid: str,
                          variant_gid: str, sku: str) -> dict[str, Any] | None:
    init_schema(conn)
    row = conn.execute(
        "SELECT * FROM merchant_managed_product_taxonomy WHERE variant_gid=?",
        (variant_gid,),
    ).fetchone()
    if row is None:
        return None
    columns = [item[1] for item in conn.execute(
        "PRAGMA table_info(merchant_managed_product_taxonomy)"
    )]
    result = dict(zip(columns, row))
    if (result["product_gid"], result["variant_gid"], result["sku"]) != (
        product_gid, variant_gid, sku,
    ):
        raise ValueError("Merchant taxonomy identity drift")
    for key in ("controlled_tags_json", "merchant_fields_json",
                "source_binding_json", "evidence_json"):
        result[key.removesuffix("_json")] = json.loads(result[key])
    return result
