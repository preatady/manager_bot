from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any

from app.config import settings
from app.database import get_effective_price, list_hot_product_ids
from app.product_names import apply_display_names
from app.services.canboso_service import canboso_service
from app.services.datammo_service import datammo_service
from app.services.taikhoan_service import taikhoan_service
from app.utils import brand_visual, normalize_text, product_token
from pricing import get_usd_to_vnd_rate, save_product_snapshot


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

HOT_CATEGORY_ORDER = ("chatgpt", "claude", "google")


class CatalogService:
    def __init__(self) -> None:
        self._products: list[dict[str, Any]] = []
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()
        self._token_map: dict[str, str] = {}
        self.provider_status: dict[str, dict[str, Any]] = {
            "taikhoan": {"label": "taikhoan.app", "configured": bool(settings.taikhoan_api_key), "ok": False, "count": 0, "error": ""},
            "canboso": {"label": "CanBoSo", "configured": settings.canboso_configured, "ok": False, "count": 0, "error": ""},
            "datammo": {"label": "DataMmo", "configured": settings.datammo_configured, "ok": False, "count": 0, "error": ""},
        }

    def clear_cache(self) -> None:
        self._loaded_at = 0.0

    async def get_products(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        cache_valid = (
            self._products
            and time.time() - self._loaded_at < settings.catalog_cache_seconds
        )
        if cache_valid and not force_refresh:
            return apply_display_names(self._products)

        async with self._lock:
            cache_valid = (
                self._products
                and time.time() - self._loaded_at < settings.catalog_cache_seconds
            )
            if cache_valid and not force_refresh:
                return apply_display_names(self._products)

            normalized: list[dict[str, Any]] = []
            errors: list[str] = []

            tasks: list[tuple[str, Any]] = []
            if settings.taikhoan_api_key:
                tasks.append(("taikhoan", taikhoan_service.get_products()))
            if settings.canboso_configured:
                tasks.append(("canboso", canboso_service.get_products(force_refresh=force_refresh)))
            if settings.datammo_configured:
                tasks.append(("datammo", datammo_service.get_catalog_products(force_refresh=force_refresh)))

            if not tasks:
                raise RuntimeError("Chưa cấu hình API nguồn hàng nào.")

            results = await asyncio.gather(
                *(task for _, task in tasks),
                return_exceptions=True,
            )

            for (provider, _), result in zip(tasks, results):
                status = self.provider_status[provider]
                status.update({"configured": True, "ok": False, "count": 0, "error": ""})
                if isinstance(result, Exception):
                    status["error"] = str(result)
                    errors.append(f"{status['label']}: {result}")
                    continue

                if provider == "taikhoan":
                    for raw in result:
                        if bool(raw.get("hiddenInBotMenu") or raw.get("hidden_in_bot_menu")):
                            continue
                        product = self._normalize_taikhoan(raw)
                        if product["id"]:
                            normalized.append(product)
                elif provider == "canboso":
                    for raw in result:
                        if bool(raw.get("hiddenInBotMenu")):
                            continue
                        is_slot = bool(raw.get("isSlotProduct")) or str(raw.get("slotProductType") or "").lower() == "slot"
                        if is_slot and not settings.canboso_include_slot_products:
                            continue
                        product = self._normalize_canboso(raw)
                        if product["id"]:
                            normalized.append(product)
                    wallet = canboso_service.last_wallet_currency
                    if wallet:
                        status["wallet_currency"] = wallet
                    if wallet == "USD" and not settings.canboso_allow_usd_wallet:
                        status["note"] = "USD wallet: catalog chỉ hiển thị, mua tự động bị khóa"
                else:
                    for raw in result:
                        product = self._normalize_datammo(raw)
                        if product["id"]:
                            normalized.append(product)
                status["count"] = sum(1 for item in normalized if item["provider"] == provider)
                status["ok"] = True

            if not normalized:
                detail = " | ".join(errors) if errors else "Không có sản phẩm khả dụng."
                raise RuntimeError(f"Không đồng bộ được catalog: {detail}")

            products = self._deduplicate_products(normalized)
            try:
                from app.admin.repository import paused_product_ids
                paused_ids = paused_product_ids()
            except Exception:
                paused_ids = set()
            for product in products:
                if str(product.get("id")) in paused_ids:
                    product["ops_paused"] = True
                    product["stock"] = 0
                    product["auto_purchase_supported"] = False

            products.sort(
                key=lambda item: (
                    item["stock"] <= 0,
                    item["display_order"],
                    item["name"].lower(),
                )
            )

            self._products = products
            self._loaded_at = time.time()
            self._token_map = {product["token"]: product["id"] for product in products}
            return apply_display_names(self._products)

    def _price_for(self, product_id: str, name: str, source_vnd: int) -> int:
        rate = max(1, get_usd_to_vnd_rate())
        source_usd = float(source_vnd) / rate
        # Đồng bộ snapshot để dashboard và bot luôn dùng cùng một bảng giá.
        sale_price = save_product_snapshot(
            product_id=product_id,
            product_name=name,
            source_price_usd=source_usd,
        )
        if sale_price is None:
            sale_price = self._round_up_thousand(source_vnd + settings.default_profit_vnd)
        return int(sale_price)

    def _base_product(
        self,
        *,
        product_id: str,
        name: str,
        description: str,
        source_vnd: int,
        stock: int,
        product_type: str,
        provider: str,
        provider_label: str,
        external_product_id: str,
        external_variant_id: str | None,
        raw: dict[str, Any],
        auto_purchase_supported: bool,
        display_order: int,
    ) -> dict[str, Any]:
        category_slug, icon, category_name = self.category_for_name(name)
        brand_icon, brand_name, brand_slug = brand_visual(name)
        sale_price = self._price_for(product_id, name, source_vnd)
        rate = max(1, get_usd_to_vnd_rate())

        return {
            "id": product_id,
            "token": product_token(product_id),
            "name": name,
            "description": description,
            "source_usd": float(source_vnd) / rate,
            "source_vnd": int(source_vnd),
            "sale_price_vnd": int(sale_price),
            "stock": max(0, int(stock)),
            "type": product_type,
            "requires_email": False,
            "requires_slot_months": False,
            "slot_durations": [],
            "manual_input_type": "",
            "auto_purchase_supported": bool(auto_purchase_supported),
            "category": category_slug,
            "category_icon": icon,
            "category_name": category_name,
            "brand_icon": brand_icon,
            "brand_name": brand_name,
            "brand_slug": brand_slug,
            "display_order": display_order,
            "provider": provider,
            "provider_label": provider_label,
            "external_product_id": external_product_id,
            "external_variant_id": external_variant_id,
            "raw": raw,
        }

    def _normalize_taikhoan(self, raw: dict[str, Any]) -> dict[str, Any]:
        product_id = str(raw.get("public_id") or raw.get("id") or raw.get("product_id") or "")
        name = str(raw.get("name") or "Sản phẩm chưa có tên").strip()
        source_vnd = int(round(self._to_float(raw.get("price") or raw.get("base_price") or 0)))
        stock = self._to_int(raw.get("stock"), 0)
        manual_input_type = str(raw.get("manual_input_type") or "").strip()
        product = self._base_product(
            product_id=product_id,
            name=name,
            description=str(raw.get("description") or ""),
            source_vnd=source_vnd,
            stock=stock,
            product_type="account",
            provider="taikhoan",
            provider_label="taikhoan.app",
            external_product_id=product_id,
            external_variant_id=None,
            raw=raw,
            auto_purchase_supported=manual_input_type == "",
            display_order=1000,
        )
        product["manual_input_type"] = manual_input_type
        return product

    def _normalize_canboso(self, raw: dict[str, Any]) -> dict[str, Any]:
        external_id = str(raw.get("_id") or raw.get("product_id") or "").strip()
        if not external_id:
            return {"id": ""}

        internal_id = f"canboso:{external_id}"
        name = str(raw.get("product_name") or raw.get("product_name_raw") or "Sản phẩm CanBoSo").strip()
        description = str(raw.get("description") or raw.get("description_raw") or "").strip()
        slot_type = str(raw.get("slotProductType") or "account").lower()
        is_slot = bool(raw.get("isSlotProduct")) or slot_type == "slot"
        product_type = "slot" if is_slot else (slot_type or "account")
        stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
        stock = max(0, self._to_int(stats.get("available"), 0))
        if is_slot and stock <= 0 and raw.get("marketAccountAvailable") is True:
            stock = 1

        wallet_currency = str(raw.get("walletCurrency") or canboso_service.last_wallet_currency or "VND").upper()
        wallet_allowed = wallet_currency == "VND" or settings.canboso_allow_usd_wallet
        auto_supported = bool(
            settings.canboso_purchase_enabled
            and wallet_allowed
            and external_id
            and stock > 0
        )

        product = self._base_product(
            product_id=internal_id,
            name=name,
            description=description,
            source_vnd=canboso_service.source_price_vnd(raw),
            stock=stock,
            product_type=product_type,
            provider="canboso",
            provider_label="CanBoSo",
            external_product_id=external_id,
            external_variant_id=None,
            raw=raw,
            auto_purchase_supported=auto_supported,
            display_order=1500,
        )
        product["requires_email"] = bool(raw.get("requiresCustomerEmail"))
        product["requires_slot_months"] = bool(raw.get("requiresSlotMonths"))
        durations = raw.get("slotDurations") or []
        if isinstance(durations, list):
            product["slot_durations"] = [
                self._to_int(value) for value in durations if self._to_int(value) > 0
            ]
        product["wallet_currency"] = wallet_currency
        product["wallet_price"] = self._to_float(raw.get("walletPricing"), 0.0)
        product["quantity_fixed"] = self._to_int(raw.get("quantityFixed"), 0) or None
        return product

    def _normalize_datammo(self, raw: dict[str, Any]) -> dict[str, Any]:
        product_id = str(raw.get("id") or "")
        name = str(raw.get("name") or "Sản phẩm DataMmo").strip()
        product_type = str(raw.get("type") or "other").lower()
        auto_supported = bool(
            settings.datammo_purchase_enabled
            and product_type != "service"
            and raw.get("external_product_id")
            and raw.get("external_variant_id")
        )
        return self._base_product(
            product_id=product_id,
            name=name,
            description=str(raw.get("description") or ""),
            source_vnd=max(0, self._to_int(raw.get("source_price_vnd"), 0)),
            stock=max(0, self._to_int(raw.get("stock"), 0)),
            product_type=product_type,
            provider="datammo",
            provider_label="DataMmo",
            external_product_id=str(raw.get("external_product_id") or ""),
            external_variant_id=str(raw.get("external_variant_id") or "") or None,
            raw=raw,
            auto_purchase_supported=auto_supported,
            display_order=2000,
        )

    def _deduplicate_products(self, products: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Không gộp sản phẩm giữa các provider: admin cần nhìn rõ nguồn hàng.
        unique: OrderedDict[tuple[str, str, int, str], dict[str, Any]] = OrderedDict()
        for product in products:
            signature = (
                str(product.get("provider") or ""),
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
            return int(float(value))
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
                if product["id"] == resolved_id or product["token"] == token_or_id
            ),
            None,
        )

    def category_page_size(self, category: str) -> int:
        try:
            from app.admin import repository as admin_repo
            return int(admin_repo.catalog_display_setting(category).get("page_size") or 4)
        except Exception:
            return 4

    def _apply_category_display_rules(
        self,
        category: str,
        products: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not products:
            return []
        try:
            from app.admin import repository as admin_repo
            rules = admin_repo.sync_catalog_display_products(category, products)
            setting = admin_repo.catalog_display_setting(category)
            signals = admin_repo.catalog_product_sales_signals([
                str(item.get("id") or "") for item in products
            ])
        except Exception:
            return sorted(
                products,
                key=lambda item: (
                    int(item.get("stock") or 0) <= 0,
                    int(item.get("display_order") or 999999),
                    str(item.get("name") or "").lower(),
                ),
            )

        visible = [
            item for item in products
            if int(rules.get(str(item.get("id")), {}).get("is_visible", 1)) == 1
        ]
        soldout_behavior = str(setting.get("soldout_behavior") or "push_bottom")
        if soldout_behavior == "hide":
            visible = [item for item in visible if int(item.get("stock") or 0) > 0]

        def product_id(item: dict[str, Any]) -> str:
            return str(item.get("id") or "")

        def base_position(item: dict[str, Any]) -> int:
            rule = rules.get(product_id(item), {})
            return int(rule.get("base_position") or item.get("display_order") or 999999)

        def pinned(item: dict[str, Any]) -> bool:
            return bool(int(rules.get(product_id(item), {}).get("is_pinned", 0)))

        def signal(item: dict[str, Any], key: str) -> int:
            return int(signals.get(product_id(item), {}).get(key) or 0)

        def stock_value(item: dict[str, Any]) -> int:
            return max(0, int(item.get("stock") or 0))

        def sale_value(item: dict[str, Any]) -> int:
            return max(0, int(item.get("sale_price_vnd") or 0))

        def stock_health(item: dict[str, Any]) -> int:
            value = stock_value(item)
            if value >= 10:
                return 3
            if value >= 5:
                return 2
            if value > 0:
                return 1
            return 0

        def soldout_key(item: dict[str, Any]) -> int:
            if soldout_behavior != "push_bottom":
                return 0
            return 1 if stock_value(item) <= 0 else 0

        mode = str(setting.get("display_mode") or "smart")
        if mode in {"hybrid", "auto"}:
            mode = "smart"

        if mode == "manual":
            visible.sort(key=lambda item: (
                soldout_key(item),
                base_position(item),
                str(item.get("name") or "").lower(),
            ))
        else:
            strategy = str(setting.get("sort_strategy") or "balanced")

            def common_prefix(item: dict[str, Any]) -> tuple[int, int]:
                # Sold-out policy always wins. A pinned but unavailable product
                # still goes down when the admin selected push_bottom.
                return (
                    soldout_key(item),
                    0 if pinned(item) else 1,
                )

            if strategy == "best_selling":
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    -signal(item, "sold_7d"),
                    -signal(item, "sold_30d"),
                    0 if signal(item, "is_hot") else 1,
                    -stock_health(item),
                    sale_value(item),
                    str(item.get("name") or "").lower(),
                ))
            elif strategy == "stock":
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    -stock_value(item),
                    0 if signal(item, "is_hot") else 1,
                    -signal(item, "sold_7d"),
                    sale_value(item),
                    str(item.get("name") or "").lower(),
                ))
            elif strategy == "price_low":
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    sale_value(item),
                    -signal(item, "sold_7d"),
                    -stock_value(item),
                    str(item.get("name") or "").lower(),
                ))
            elif strategy == "price_high":
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    -sale_value(item),
                    -signal(item, "sold_7d"),
                    -stock_value(item),
                    str(item.get("name") or "").lower(),
                ))
            elif strategy == "name":
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    str(item.get("name") or "").lower(),
                    sale_value(item),
                ))
            else:  # balanced
                visible.sort(key=lambda item: (
                    *common_prefix(item),
                    0 if signal(item, "is_hot") else 1,
                    -signal(item, "sold_7d"),
                    -signal(item, "sold_30d"),
                    -stock_health(item),
                    sale_value(item),
                    str(item.get("name") or "").lower(),
                ))

        max_visible = max(0, int(setting.get("max_visible") or 0))
        if max_visible:
            visible = visible[:max_visible]
        return visible

    async def categories(self) -> list[dict[str, Any]]:
        """Return category counters that match what Telegram will actually render.

        v18 introduced per-category display rules (hide/show, max_visible and sold-out
        behaviour).  The old counter only looked at ``is_visible`` so the number on a
        category button could disagree with the products shown after opening it.
        Keep one source of truth by calculating each counter through the same display
        pipeline used by :meth:`by_category`.
        """
        products = await self.get_products()
        counts: OrderedDict[str, int] = OrderedDict()
        total_effective = 0

        for slug, _, _, _ in CATEGORY_RULES:
            category_products = [item for item in products if item["category"] == slug]
            effective_products = self._apply_category_display_rules(slug, category_products)
            count = len(effective_products)
            counts[slug] = count
            total_effective += count

        result = [
            {
                "slug": "all",
                "icon": "📋",
                "name": "Tất cả sản phẩm",
                "count": total_effective,
            }
        ]
        for slug, icon, label, _ in CATEGORY_RULES:
            count = counts.get(slug, 0)
            if count > 0:
                result.append({"slug": slug, "icon": icon, "name": label, "count": count})
        return result

    async def by_category(self, category: str) -> list[dict[str, Any]]:
        products = await self.get_products()
        if category == "all":
            groups: list[dict[str, Any]] = []
            for slug, _, _, _ in CATEGORY_RULES:
                category_products = [item for item in products if item["category"] == slug]
                groups.extend(self._apply_category_display_rules(slug, category_products))
            return groups
        category_products = [item for item in products if item["category"] == category]
        return self._apply_category_display_rules(category, category_products)

    async def hot_products(self) -> list[dict[str, Any]]:
        products = await self.get_products()
        try:
            from app.admin import repository as admin_repo
            display_rules = admin_repo.catalog_display_rule_map()
        except Exception:
            display_rules = {}
        eligible = [
            item for item in products
            if item["category"] in HOT_CATEGORY_ORDER
            and item["stock"] > 0
            and int(display_rules.get(str(item.get("id")), {}).get("is_visible", 1)) == 1
        ]
        if not eligible:
            return []

        product_map = {item["id"]: item for item in eligible}
        configured_ids = list_hot_product_ids()
        selected: list[dict[str, Any]] = []
        selected_ids: set[str] = set()
        for product_id in configured_ids:
            product = product_map.get(product_id)
            if product and product_id not in selected_ids:
                selected.append(product)
                selected_ids.add(product_id)
                if len(selected) >= settings.hot_product_limit:
                    return selected

        grouped: dict[str, list[dict[str, Any]]] = {category: [] for category in HOT_CATEGORY_ORDER}
        for product in eligible:
            if product["id"] not in selected_ids:
                grouped[product["category"]].append(product)
        for group in grouped.values():
            group.sort(key=lambda item: (item["display_order"], item["sale_price_vnd"], -item["stock"], item["name"].lower()))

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
