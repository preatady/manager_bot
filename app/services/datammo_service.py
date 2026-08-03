from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import settings


class DataMmoAPIError(RuntimeError):
    """Lỗi chắc chắn từ DataMmo; có thể hoàn tiền đơn nội bộ."""


class DataMmoUnknownResultError(DataMmoAPIError):
    """Không biết request mua đã được DataMmo xử lý hay chưa (ví dụ read-timeout)."""


class DataMmoService:
    def __init__(self) -> None:
        self.base_url = settings.datammo_base_url.rstrip("/")
        self.api_token = settings.datammo_api_token
        cache_dir = settings.database_path.parent
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_path = cache_dir / "datammo_catalog_cache.json"
        self.lock_path = cache_dir / "datammo_catalog_cache.lock"
        self._purchase_lock = asyncio.Lock()
        self._last_purchase_at = 0.0

    @property
    def configured(self) -> bool:
        return settings.datammo_configured

    @property
    def purchase_enabled(self) -> bool:
        return bool(self.configured and settings.datammo_purchase_enabled)

    def _require_key(self) -> None:
        if not self.configured:
            raise DataMmoAPIError(
                "Chưa cấu hình DATAMMO_API_TOKEN hoặc DataMmo đang bị tắt."
            )

    def _headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        self._require_key()
        headers = {
            "x-api-token": self.api_token,
            "Accept": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        is_purchase: bool = False,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        timeout = httpx.Timeout(35.0, connect=15.0, read=35.0)
        headers = self._headers(idempotency_key=idempotency_key)

        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=timeout,
                headers=headers,
                follow_redirects=True,
            ) as client:
                response = await client.request(method, path, **kwargs)
        except httpx.ReadTimeout as exc:
            if is_purchase:
                raise DataMmoUnknownResultError(
                    "DataMmo phản hồi quá chậm sau khi gửi lệnh mua; đơn được chuyển sang đối soát để tránh mua trùng."
                ) from exc
            raise DataMmoAPIError("DataMmo phản hồi quá chậm.") from exc
        except httpx.ConnectError as exc:
            raise DataMmoAPIError("Không thể kết nối tới DataMmo.") from exc
        except httpx.HTTPError as exc:
            if is_purchase:
                raise DataMmoUnknownResultError(
                    "Kết nối DataMmo bị gián đoạn trong lúc tạo đơn; đơn được chuyển sang đối soát."
                ) from exc
            raise DataMmoAPIError("Không thể kết nối tới DataMmo.") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise DataMmoAPIError(
                f"DataMmo trả dữ liệu không hợp lệ (HTTP {response.status_code})."
            ) from exc

        if not isinstance(data, dict):
            raise DataMmoAPIError("DataMmo không trả về JSON object.")

        if response.status_code == 429:
            raise DataMmoAPIError(
                str(data.get("message") or "DataMmo đang giới hạn tần suất.")
            )

        if response.status_code >= 400 or data.get("success") is False:
            error = data.get("error")
            if isinstance(error, dict):
                error = error.get("message") or error.get("code")
            message = (
                data.get("message")
                or data.get("detail")
                or error
                or data.get("code")
                or f"HTTP {response.status_code}"
            )
            raise DataMmoAPIError(str(message))

        return data

    async def get_profile(self) -> dict[str, Any]:
        return await self._request("GET", "/users/profile")

    async def get_balance(self) -> dict[str, Any]:
        profile = await self.get_profile()
        payload = profile.get("data") if isinstance(profile.get("data"), dict) else {}
        return {
            "success": True,
            "balance": int(float(payload.get("walletBalance") or 0)),
            "username": str(payload.get("username") or ""),
            "email": str(payload.get("email") or ""),
            "raw": profile,
        }

    async def get_product_ids(self) -> list[str]:
        if settings.datammo_product_ids:
            return list(settings.datammo_product_ids)[: settings.datammo_max_products]

        ids: list[str] = []
        offset = 0
        limit = 25

        while len(ids) < settings.datammo_max_products:
            # Theo docs DataMmo, /products/ids có thể gọi chỉ với limit/offset/sort.
            # Một số phiên bản backend trả "Product not found" khi gửi type=ALL,
            # nên ưu tiên request tối giản và có fallback.
            request_variants = [
                {"limit": limit, "offset": offset, "sort": "FEATURED"},
                {"limit": limit, "offset": offset},
            ]

            response = None
            last_error: Exception | None = None
            for params in request_variants:
                try:
                    response = await self._request(
                        "GET",
                        "/products/ids",
                        params=params,
                    )
                    break
                except DataMmoAPIError as exc:
                    last_error = exc

            if response is None:
                raise DataMmoAPIError(
                    f"Không lấy được danh sách sản phẩm DataMmo: {last_error or 'unknown error'}"
                )
            raw_data = response.get("data") or []
            if isinstance(raw_data, dict):
                raw_data = raw_data.get("ids") or raw_data.get("items") or []
            if not isinstance(raw_data, list):
                raise DataMmoAPIError("API products/ids không trả về danh sách ID.")

            page_ids = [str(item) for item in raw_data if str(item or "").strip()]
            ids.extend(page_ids)
            ids = ids[: settings.datammo_max_products]

            pagination = response.get("pagination") if isinstance(response.get("pagination"), dict) else {}
            data_container = response.get("data") if isinstance(response.get("data"), dict) else {}
            has_more_value = response.get("hasMore")
            if has_more_value is None:
                has_more_value = pagination.get("hasMore")
            if has_more_value is None:
                has_more_value = data_container.get("hasMore")
            has_more = bool(has_more_value)
            if not page_ids or not has_more or len(ids) >= settings.datammo_max_products:
                break
            offset += len(page_ids)

        return ids

    async def get_product_info(self, product_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/products/info/{product_id}")

    async def get_variant(self, variant_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/products/variant/{variant_id}")

    async def _fetch_catalog_products(self) -> list[dict[str, Any]]:
        """Gọi API và tách mỗi variant thành một sản phẩm bán được."""
        if not self.configured:
            return []

        product_ids = await self.get_product_ids()
        if not product_ids:
            return []

        semaphore = asyncio.Semaphore(4)

        async def load_one(product_id: str) -> dict[str, Any] | Exception:
            async with semaphore:
                try:
                    return await self.get_product_info(product_id)
                except Exception as exc:  # một sản phẩm lỗi không làm sập toàn catalog
                    return exc

        responses = await asyncio.gather(*(load_one(pid) for pid in product_ids))
        result: list[dict[str, Any]] = []

        for product_id, response in zip(product_ids, responses):
            if isinstance(response, Exception):
                continue
            payload = response.get("data") if isinstance(response.get("data"), dict) else {}
            product_type = str(payload.get("type") or "OTHER").upper()
            if product_type == "SERVICE" and not settings.datammo_include_service:
                continue

            title = str(payload.get("title") or "Sản phẩm DataMmo").strip()
            description = str(
                payload.get("shortDescription")
                or payload.get("description")
                or ""
            ).strip()
            variants = payload.get("variants") or []
            if not isinstance(variants, list):
                variants = []

            # Endpoint mua PRODUCT yêu cầu variantId. Không tự tạo variant giả.
            for variant in variants:
                if not isinstance(variant, dict):
                    continue
                variant_id = str(variant.get("id") or "").strip()
                if not variant_id:
                    continue
                variant_name = str(variant.get("name") or "").strip()
                price_raw = variant.get("price")
                if price_raw in (None, ""):
                    price_raw = payload.get("price") or 0
                try:
                    price_vnd = int(round(float(price_raw) * settings.datammo_price_multiplier))
                except (TypeError, ValueError):
                    price_vnd = 0
                try:
                    stock = int(variant.get("stock") if variant.get("stock") is not None else payload.get("stock") or 0)
                except (TypeError, ValueError):
                    stock = 0

                display_name = title
                if variant_name and variant_name.lower() not in title.lower():
                    display_name = f"{title} — {variant_name}"

                internal_id = f"datammo:{product_id}:{variant_id}"
                result.append(
                    {
                        "id": internal_id,
                        "provider": "datammo",
                        "provider_label": "DataMmo",
                        "external_product_id": str(payload.get("id") or product_id),
                        "external_variant_id": variant_id,
                        "name": display_name,
                        "description": description,
                        "source_price_vnd": max(0, price_vnd),
                        "stock": max(0, stock),
                        "type": product_type.lower(),
                        "seller_id": str(payload.get("sellerId") or ""),
                        "image_url": str(payload.get("imageUrl") or ""),
                        "raw_product": payload,
                        "raw_variant": variant,
                    }
                )

        return result

    def _read_catalog_cache(self, *, allow_stale: bool = False) -> list[dict[str, Any]] | None:
        try:
            age = time.time() - self.cache_path.stat().st_mtime
            if not allow_stale and age > settings.catalog_cache_seconds:
                return None
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            products = payload.get("products") if isinstance(payload, dict) else None
            if isinstance(products, list):
                return [item for item in products if isinstance(item, dict)]
        except (OSError, ValueError, TypeError):
            return None
        return None

    def _write_catalog_cache(self, products: list[dict[str, Any]]) -> None:
        temp_path = self.cache_path.with_suffix(".tmp")
        payload = {"updated_at": time.time(), "products": products}
        temp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp_path, self.cache_path)

    def _acquire_cache_lock(self) -> bool:
        try:
            if self.lock_path.exists() and time.time() - self.lock_path.stat().st_mtime > 120:
                self.lock_path.unlink(missing_ok=True)
            descriptor = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, str(os.getpid()).encode("ascii", errors="ignore"))
            os.close(descriptor)
            return True
        except FileExistsError:
            return False
        except OSError:
            return False

    async def get_catalog_products(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Cache chung trên ổ đĩa để bot và web không gọi DataMmo trùng nhau."""
        if not self.configured:
            return []

        if not force_refresh:
            cached = self._read_catalog_cache()
            if cached is not None:
                return cached

        acquired = self._acquire_cache_lock()
        if not acquired:
            # Process còn lại (bot hoặc web) đang đồng bộ. Chờ cache mới tối đa 25 giây.
            previous_mtime = self.cache_path.stat().st_mtime if self.cache_path.exists() else 0.0
            for _ in range(50):
                await asyncio.sleep(0.5)
                if self.cache_path.exists() and self.cache_path.stat().st_mtime > previous_mtime:
                    cached = self._read_catalog_cache(allow_stale=True)
                    if cached is not None:
                        return cached
            stale = self._read_catalog_cache(allow_stale=True)
            if stale is not None:
                return stale
            raise DataMmoAPIError("DataMmo đang được đồng bộ bởi tiến trình khác. Hãy thử lại sau.")

        try:
            products = await self._fetch_catalog_products()
            self._write_catalog_cache(products)
            return products
        except Exception:
            stale = self._read_catalog_cache(allow_stale=True)
            if stale is not None:
                return stale
            raise
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    async def purchase(
        self,
        *,
        product_id: str,
        variant_id: str,
        quantity: int,
        idempotency_key: str,
        coupon_code: str | None = None,
        product_type: str = "account",
    ) -> dict[str, Any]:
        if not self.purchase_enabled:
            raise DataMmoAPIError(
                "Mua hàng DataMmo đang bị tắt. Kiểm tra DATAMMO_PURCHASE_ENABLED."
            )

        normalized_type = str(product_type or "").upper()
        if normalized_type == "SERVICE":
            if not settings.datammo_include_service:
                raise DataMmoAPIError("Sản phẩm SERVICE đang bị khóa an toàn.")
            raise DataMmoAPIError(
                "Bản tích hợp hiện chưa tự động gửi đơn SERVICE vì cần completionDays/personalNote."
            )

        payload: dict[str, Any] = {
            "productId": product_id,
            "variantId": variant_id,
            "quantity": max(1, int(quantity)),
        }
        if coupon_code:
            payload["couponCode"] = str(coupon_code)

        # DataMmo giới hạn tối đa 20 lệnh mua/phút và yêu cầu cách nhau ít nhất 3 giây.
        async with self._purchase_lock:
            elapsed = time.monotonic() - self._last_purchase_at
            if elapsed < 3.05:
                await asyncio.sleep(3.05 - elapsed)
            try:
                return await self._request(
                    "POST",
                    "/orders",
                    json=payload,
                    is_purchase=True,
                    idempotency_key=idempotency_key,
                )
            finally:
                self._last_purchase_at = time.monotonic()

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/orders/{order_id}")



datammo_service = DataMmoService()
