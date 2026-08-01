from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any

from app.config import settings
from app.database import get_effective_price, list_hot_product_ids
from app.services.taikhoan_service import taikhoan_service
from app.utils import brand_visual, normalize_text, product_token


CATEGORY_RULES: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("chatgpt", "🤖", "ChatGPT / OpenAI", ("chatgpt", "chat gpt", "openai", "codex", "gpt plus")),
    ("claude", "🟠", "Claude", ("claude",)),
    ("google", "✨", "Gemini / Google", ("gemini", "google ai", "google one", "veo")),
    ("grok", "⚡", "Grok", ("grok", "xai", "x.ai")),
    ("capcut", "✂️", "CapCut", ("capcut",)),
    ("adobe", "🎨", "Adobe", ("adobe", "photoshop", "lightroom", "premiere")),
    ("netflix", "🔴", "Netflix", ("netflix",)),
    ("canva", "🖼️", "Canva", ("canva",)),
    ("cursor", "🖥️", "Cursor", ("cursor", "kiro")),
    ("deepseek", "🐋", "DeepSeek", ("deepseek",)),
    ("microsoft", "🪟", "Microsoft", ("microsoft", "office", "windows")),
    ("video_ai", "🎞️", "AI Video / Creative", ("kling", "krea", "openart", "open art", "suno")),
    ("vpn", "🛡️", "VPN", ("vpn", "expressvpn", "express vpn", "hma")),
    ("spotify", "🎧", "Spotify", ("spotify",)),
    ("duolingo", "🦉", "Duolingo", ("duolingo",)),
    ("youtube", "▶️", "YouTube", ("youtube",)),
    ("other", "📦", "Khác", ()),
]

# Mua nhanh chỉ lấy ba nhóm người dùng yêu cầu.
HOT_CATEGORY_ORDER = ("chatgpt", "claude", "google")


class CatalogService:
    def __init__(self) -> None:
        self._products: list[dict[str, Any]] = []
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()
        self._token_map: dict[str, str] = {}

    def clear_cache(self) -> None:
        self._loaded_at = 0.0

    async def get_products(
        self,
        *,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        cache_valid = (
            self._products
            and time.time() - self._loaded_at < settings.catalog_cache_seconds
        )

        if cache_valid and not force_refresh:
            return self._products

        async with self._lock:
            cache_valid = (
                self._products
                and time.time() - self._loaded_at < settings.catalog_cache_seconds
            )

            if cache_valid and not force_refresh:
                return self._products

            source_products = await taikhoan_service.get_products()
            normalized: list[dict[str, Any]] = []

            for raw in source_products:
                if bool(raw.get("hiddenInBotMenu") or raw.get("hidden_in_bot_menu")):
                    continue

                product = self._normalize_product(raw)
                if product["id"]:
                    normalized.append(product)

            products = self._deduplicate_products(normalized)
            products.sort(
                key=lambda item: (
                    item["stock"] <= 0,
                    item["display_order"],
                    item["name"].lower(),
                )
            )

            self._products = products
            self._loaded_at = time.time()
            self._token_map = {
                product["token"]: product["id"]
                for product in products
            }

            return self._products

    def _normalize_product(self, raw: dict[str, Any]) -> dict[str, Any]:
        product_id = str(
            raw.get("public_id")
            or raw.get("id")
            or raw.get("product_id")
            or ""
        )

        name = str(raw.get("name") or "Sản phẩm chưa có tên").strip()

        source_vnd = self._to_float(
            raw.get("price")
            or raw.get("base_price")
            or 0
        )
        source_usd = self._to_float(
            raw.get("price_usdt")
            or raw.get("base_price_usdt")
            or 0
        )

        sale_price = get_effective_price(product_id)
        if sale_price is None:
            sale_price = self._round_up_thousand(
                source_vnd + settings.default_profit_vnd
            )

        stock = self._to_int(raw.get("stock"), 0)
        manual_input_type = str(raw.get("manual_input_type") or "").strip()
        # Partner docs hiện chỉ công khai payload buy gồm product_id + quantity.
        # Sản phẩm đòi recipient/manual input vẫn hiển thị nhưng bot khóa mua tự động
        # để tránh trừ tiền rồi bị INVALID_RECIPIENT_INPUT.
        auto_purchase_supported = manual_input_type == ""

        category_slug, icon, category_name = self.category_for_name(name)
        brand_icon, brand_name, brand_slug = brand_visual(name)

        return {
            "id": product_id,
            "token": product_token(product_id),
            "name": name,
            "description": str(raw.get("description") or ""),
            "source_usd": source_usd,
            "source_vnd": int(round(source_vnd)),
            "sale_price_vnd": int(round(sale_price)),
            "stock": stock,
            "type": "account",
            "requires_email": False,
            "requires_slot_months": False,
            "slot_durations": [],
            "manual_input_type": manual_input_type,
            "auto_purchase_supported": auto_purchase_supported,
            "category": category_slug,
            "category_icon": icon,
            "category_name": category_name,
            "brand_icon": brand_icon,
            "brand_name": brand_name,
            "brand_slug": brand_slug,
            "display_order": 9999,
            "raw": raw,
        }

    def _deduplicate_products(
        self,
        products: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Loại bản ghi trùng hoàn toàn nhưng không gộp các gói khác thời hạn.

        Chữ, giá bán và loại sản phẩm phải giống nhau mới được xem là trùng.
        Khi trùng, giữ nguồn có tồn kho cao hơn để giảm lỗi hết hàng.
        """

        unique: OrderedDict[tuple[str, int, str], dict[str, Any]] = OrderedDict()

        for product in products:
            signature = (
                normalize_text(product["name"]),
                int(product["sale_price_vnd"]),
                str(product["type"]),
            )
            current = unique.get(signature)

            if current is None or int(product["stock"]) > int(current["stock"]):
                unique[signature] = product

        return list(unique.values())

    @staticmethod
    def _to_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _round_up_thousand(value: float) -> int:
        number = int(value)
        return ((number + 999) // 1000) * 1000

    def category_for_name(self, name: str) -> tuple[str, str, str]:
        normalized = normalize_text(name)

        for slug, icon, label, keywords in CATEGORY_RULES:
            if slug == "other":
                continue
            if any(keyword in normalized for keyword in keywords):
                return slug, icon, label

        return "other", "📦", "Khác"

    async def get_product(self, token_or_id: str) -> dict[str, Any] | None:
        products = await self.get_products()
        resolved_id = self._token_map.get(token_or_id, token_or_id)

        return next(
            (
                product
                for product in products
                if product["id"] == resolved_id
                or product["token"] == token_or_id
            ),
            None,
        )

    async def categories(self) -> list[dict[str, Any]]:
        products = await self.get_products()
        counts: OrderedDict[str, int] = OrderedDict(
            (slug, 0) for slug, _, _, _ in CATEGORY_RULES
        )

        for product in products:
            counts[product["category"]] += 1

        result = [
            {
                "slug": "all",
                "icon": "📋",
                "name": "Tất cả sản phẩm",
                "count": len(products),
            }
        ]

        for slug, icon, label, _ in CATEGORY_RULES:
            count = counts.get(slug, 0)
            if count > 0:
                result.append(
                    {
                        "slug": slug,
                        "icon": icon,
                        "name": label,
                        "count": count,
                    }
                )

        return result

    async def by_category(self, category: str) -> list[dict[str, Any]]:
        products = await self.get_products()
        if category == "all":
            return products
        return [item for item in products if item["category"] == category]

    async def hot_products(self) -> list[dict[str, Any]]:
        products = await self.get_products()
        eligible = [
            item
            for item in products
            if item["category"] in HOT_CATEGORY_ORDER
            and item["stock"] > 0
        ]

        if not eligible:
            return []

        product_map = {item["id"]: item for item in eligible}
        configured_ids = list_hot_product_ids()
        selected: list[dict[str, Any]] = []
        selected_ids: set[str] = set()

        # Tôn trọng sản phẩm admin ghim, nhưng chỉ trong ChatGPT/Claude/Gemini.
        for product_id in configured_ids:
            product = product_map.get(product_id)
            if product and product_id not in selected_ids:
                selected.append(product)
                selected_ids.add(product_id)
                if len(selected) >= settings.hot_product_limit:
                    return selected

        grouped: dict[str, list[dict[str, Any]]] = {
            category: [] for category in HOT_CATEGORY_ORDER
        }

        for product in eligible:
            if product["id"] not in selected_ids:
                grouped[product["category"]].append(product)

        for group in grouped.values():
            group.sort(
                key=lambda item: (
                    item["display_order"],
                    item["sale_price_vnd"],
                    -item["stock"],
                    item["name"].lower(),
                )
            )

        # Chọn luân phiên để một hãng không chiếm toàn bộ danh sách hot.
        while len(selected) < settings.hot_product_limit:
            added = False
            for category in HOT_CATEGORY_ORDER:
                group = grouped[category]
                if group:
                    product = group.pop(0)
                    selected.append(product)
                    selected_ids.add(product["id"])
                    added = True
                    if len(selected) >= settings.hot_product_limit:
                        break
            if not added:
                break

        return selected


catalog_service = CatalogService()
