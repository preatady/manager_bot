from __future__ import annotations

import re
from typing import Any

from app.database import connection
from app.utils import utc_now_iso


def _ensure_table() -> None:
    """Create the display-name table lazily in the shared bot database."""
    with connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_product_display_names (
                product_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )


def _clean_display_name(value: str) -> str:
    clean = re.sub(r"\s+", " ", str(value or "").replace("\x00", " ")).strip()
    if not clean:
        raise ValueError("Tên sản phẩm không được để trống.")
    if len(clean) > 180:
        raise ValueError("Tên sản phẩm tối đa 180 ký tự.")
    return clean


def product_display_name_map() -> dict[str, str]:
    _ensure_table()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT product_id, display_name
            FROM admin_product_display_names
            WHERE TRIM(display_name) <> ''
            """
        ).fetchall()
    return {
        str(row["product_id"]): str(row["display_name"]).strip()
        for row in rows
        if str(row["product_id"]).strip() and str(row["display_name"]).strip()
    }


def set_product_display_name(product_id: str, display_name: str) -> str:
    _ensure_table()
    clean_id = str(product_id or "").strip()
    if not clean_id:
        raise ValueError("Product ID không hợp lệ.")
    clean_name = _clean_display_name(display_name)
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_product_display_names(product_id, display_name, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(product_id) DO UPDATE SET
                display_name = excluded.display_name,
                updated_at = excluded.updated_at
            """,
            (clean_id, clean_name, utc_now_iso()),
        )
    return clean_name


def apply_display_names(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Apply admin display names without touching provider IDs/mappings.

    `_provider_name` keeps the real upstream name so removing/changing an alias
    can safely restore it even while CatalogService is serving its RAM cache.
    """
    try:
        aliases = product_display_name_map()
    except Exception:
        return products

    for product in products:
        product_id = str(product.get("id") or "").strip()
        provider_name = str(
            product.get("_provider_name")
            or product.get("name")
            or "Sản phẩm"
        ).strip()
        product["_provider_name"] = provider_name
        product["name"] = aliases.get(product_id) or provider_name
    return products
