from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any

from app.config import settings
from app.database import (
    get_effective_price,
    get_product_hot_metrics,
    list_hot_product_ids,
    record_catalog_stock,
)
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
    ("cursor", "🖥️", "Cursor", ("cursor",)),  # Kiro/AWS không phải Cursor; để vào Khác nếu chưa có category riêng.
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
            return self._products

        async with self._lock:
            cache_valid = (
                self._products
                and time.time() - self._loaded_at < settings.catalog_cache_seconds
            )
            if cache_valid and not force_refresh:
                return self._products

            normalized: list[dict[str, Any]] = []
            errors: list[str] = []

            tasks: list[tuple[str, Any]] = []
            if settings.taikhoan_api_key:
                tasks.append(("taikhoan", taikhoan_service.get_products()))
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
                    status["count"] = sum(1 for item in normalized if item["provider"] == provider)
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

            # Học biến động tồn kho từ số liệu provider thật. Phải ghi trước
            # khi áp dụng "paused" của admin để không hiểu nhầm sản phẩm bị
            # tạm ẩn là vừa bán hết.
            try:
                record_catalog_stock(products)
            except Exception:
                # Tracking hot là lớp bổ trợ; tuyệt đối không làm catalog chính
                # hỏng nếu database lịch sử gặp sự cố cục bộ.
                pass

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
            return self._products

    def _price_for(self, product_id: str, name: str, source_vnd: int) -> int:
        rate = max(1, get_usd_to_vnd_rate())
        source_usd = float(source_vnd) / rate
        # Đồng bộ snapshot để dashboard và bot luôn dùng cùng một bảng giá.
        save_product_snapshot(
            product_id=product_id,
            product_name=name,
            source_price_usd=source_usd,
        )
        sale_price = get_effective_price(product_id)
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
        # Không gộp sản phẩm giữa hai provider: admin cần nhìn rõ nguồn hàng.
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

    async def categories(self) -> list[dict[str, Any]]:
        products = await self.get_products()
        counts: OrderedDict[str, int] = OrderedDict((slug, 0) for slug, _, _, _ in CATEGORY_RULES)
        for product in products:
            counts[product["category"]] += 1
        result = [{"slug": "all", "icon": "📋", "name": "Tất cả sản phẩm", "count": len(products)}]
        for slug, icon, label, _ in CATEGORY_RULES:
            count = counts.get(slug, 0)
            if count > 0:
                result.append({"slug": slug, "icon": icon, "name": label, "count": count})
        return result

    async def by_category(self, category: str) -> list[dict[str, Any]]:
        products = await self.get_products()
        if category == "all":
            return self._smart_rank_products(products)
        return self._smart_rank_products(
            [item for item in products if item["category"] == category]
        )

    @staticmethod
    def _hot_score(
        product: dict[str, Any],
        metric: dict[str, Any],
        manual_rank: int | None,
    ) -> int:
        """Điểm hot dựa trên demand thật, không dựa đơn thuần vào tồn kho.

        Tín hiệu mạnh nhất là chu kỳ nhập lại -> bán hết, sau đó là lượng tồn
        giảm nhanh và đơn mua hoàn tất. Manual /hotadd vẫn hoạt động như một
        boost để admin can thiệp khi cần, nhưng không khóa cứng toàn bộ list.
        """
        decrease_units = int(metric.get("decrease_units_7d") or 0)
        decrease_events = int(metric.get("decrease_events_7d") or 0)
        restocks = int(metric.get("restock_events_14d") or 0)
        sold_outs = int(metric.get("sold_out_events_14d") or 0)
        fast_cycles = int(metric.get("fast_sellout_cycles_14d") or 0)
        completed_qty = int(metric.get("completed_qty_14d") or 0)
        completed_orders = int(metric.get("completed_orders_14d") or 0)
        cycles = min(restocks, sold_outs)

        score = 0
        score += min(140, completed_qty * 14)
        score += min(60, completed_orders * 6)
        score += min(120, decrease_units * 3)
        score += min(60, decrease_events * 12)
        score += min(135, sold_outs * 45)
        score += min(84, restocks * 28)
        score += min(120, cycles * 40)
        score += min(240, fast_cycles * 80)

        # Low-stock chỉ là tín hiệu phụ và chỉ được cộng khi đã có demand thật.
        # Tránh hiểu sai sản phẩm vốn nhập ít là "hot".
        has_activity = any(
            (decrease_units, decrease_events, restocks, sold_outs, fast_cycles, completed_qty)
        )
        stock = max(0, int(product.get("stock") or 0))
        if has_activity and 0 < stock <= 5:
            score += 8

        if manual_rank is not None:
            score += max(120, 260 - manual_rank * 15)

        return int(score)

    def _smart_rank_products(
        self,
        products: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not products:
            return []

        ids = [str(item.get("id") or "") for item in products]
        try:
            metrics = get_product_hot_metrics(ids)
        except Exception:
            metrics = {}

        # /hotadd cũ vẫn có tác dụng, nhưng là boost thay vì ép cứng thứ tự.
        manual_ids = list_hot_product_ids()
        manual_rank = {product_id: index for index, product_id in enumerate(manual_ids)}
        category_rank = {slug: index for index, slug in enumerate(HOT_CATEGORY_ORDER)}

        def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
            product_id = str(item.get("id") or "")
            metric = metrics.get(product_id, {})
            score = self._hot_score(item, metric, manual_rank.get(product_id))
            item["hot_score"] = score
            item["hot_signals"] = metric
            return (
                int(item.get("stock") or 0) <= 0,
                -score,
                category_rank.get(str(item.get("category") or ""), 99),
                int(item.get("display_order") or 9999),
                int(item.get("sale_price_vnd") or 0),
                str(item.get("name") or "").lower(),
            )

        return sorted(products, key=sort_key)

    async def hot_products(self) -> list[dict[str, Any]]:
        products = await self.get_products()
        # Rà toàn bộ catalog: brand nào có demand thực cũng có thể lên Hot.
        eligible = [item for item in products if int(item.get("stock") or 0) > 0]
        if not eligible:
            return []
        ranked = self._smart_rank_products(eligible)
        limit = settings.hot_product_limit

        # Có dữ liệu demand thì ưu tiên tuyệt đối theo score. Phần còn thiếu
        # được fill round-robin theo brand/category để màn Hot ban đầu không
        # bị 8 sản phẩm ChatGPT giống nhau khi hệ thống chưa học đủ lịch sử.
        selected = [item for item in ranked if int(item.get("hot_score") or 0) > 0][:limit]
        if len(selected) >= limit:
            return selected

        selected_ids = {str(item.get("id") or "") for item in selected}
        fallback = [item for item in ranked if str(item.get("id") or "") not in selected_ids]

        category_order = list(HOT_CATEGORY_ORDER)
        for item in fallback:
            category = str(item.get("category") or "other")
            if category not in category_order:
                category_order.append(category)

        grouped: dict[str, list[dict[str, Any]]] = {category: [] for category in category_order}
        for item in fallback:
            grouped.setdefault(str(item.get("category") or "other"), []).append(item)

        while len(selected) < limit:
            added = False
            for category in category_order:
                group = grouped.get(category) or []
                if not group:
                    continue
                selected.append(group.pop(0))
                added = True
                if len(selected) >= limit:
                    break
            if not added:
                break

        return selected


catalog_service = CatalogService()
