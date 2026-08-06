from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.config import settings
from pricing import get_usd_to_vnd_rate


class CanBoSoAPIError(RuntimeError):
    """Lỗi có phản hồi rõ ràng từ CanBoSo hoặc lỗi GET an toàn để retry sau."""


class CanBoSoUnknownResultError(CanBoSoAPIError):
    """POST mua hàng không nhận được kết quả cuối cùng; không được refund mù."""


class CanBoSoService:
    PRODUCTS_PATH = "/api/v2/telegram-buyer/products"
    BALANCE_PATH = "/api/v2/telegram-buyer/balance"
    PURCHASE_PATH = "/api/v2/telegram-buyer/purchase"

    def __init__(self) -> None:
        self.base_url = settings.canboso_base_url.rstrip("/")
        self.api_key = settings.canboso_api_key
        self._products_cache: list[dict[str, Any]] = []
        self._products_loaded_at = 0.0
        self._products_lock = asyncio.Lock()
        self.last_wallet_currency = ""
        self.last_bot_source = ""

    @property
    def configured(self) -> bool:
        return settings.canboso_configured

    @property
    def purchase_enabled(self) -> bool:
        return bool(self.configured and settings.canboso_purchase_enabled)

    def _require_key(self) -> None:
        if not self.api_key:
            raise CanBoSoAPIError("Chưa cấu hình CANBOSO_API_KEY trong file .env.")

    @staticmethod
    def _error_message(data: Any, status_code: int) -> str:
        if isinstance(data, dict):
            for key in ("message", "detail", "error", "code"):
                value = data.get(key)
                if isinstance(value, dict):
                    value = value.get("message") or value.get("code")
                if value not in (None, ""):
                    return str(value)
        return f"HTTP {status_code}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        is_purchase: bool = False,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self._require_key()
        timeout = httpx.Timeout(25.0, connect=12.0, read=25.0, write=20.0)
        headers = {"Accept": "application/json"}
        if is_purchase:
            if not idempotency_key or len(str(idempotency_key)) < 8:
                raise CanBoSoAPIError("CanBoSo yêu cầu Idempotency-Key hợp lệ khi mua hàng.")
            headers["Idempotency-Key"] = str(idempotency_key)[:128]

        # GET không cần retry vòng lặp ở đây vì CatalogService đã có cache.
        # Purchase được retry đúng 1 lần với CÙNG Idempotency-Key: Swagger cam kết
        # request giống hệt với cùng key sẽ trả lại response ban đầu.
        attempts = 2 if is_purchase else 1
        last_transport_error: Exception | None = None

        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(
                    base_url=self.base_url,
                    timeout=timeout,
                    headers=headers,
                ) as client:
                    response = await client.request(method, path, **kwargs)
            except (httpx.TimeoutException, httpx.NetworkError, httpx.TransportError) as exc:
                last_transport_error = exc
                if is_purchase and attempt + 1 < attempts:
                    await asyncio.sleep(0.65)
                    continue
                if is_purchase:
                    raise CanBoSoUnknownResultError(
                        "Kết nối tới CanBoSo bị gián đoạn sau khi gửi yêu cầu mua. "
                        "Không thể xác nhận giao dịch đã thành công hay chưa."
                    ) from exc
                raise CanBoSoAPIError("Không thể kết nối tới CanBoSo.") from exc

            try:
                data = response.json()
            except ValueError as exc:
                if is_purchase:
                    raise CanBoSoUnknownResultError(
                        f"CanBoSo trả dữ liệu không xác định (HTTP {response.status_code})."
                    ) from exc
                raise CanBoSoAPIError(
                    f"CanBoSo trả dữ liệu không hợp lệ (HTTP {response.status_code})."
                ) from exc

            if not isinstance(data, dict):
                if is_purchase:
                    raise CanBoSoUnknownResultError("CanBoSo không trả về JSON object hợp lệ.")
                raise CanBoSoAPIError("CanBoSo không trả về JSON object hợp lệ.")

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After") or (
                    data.get("rateLimit", {}).get("retryAfter")
                    if isinstance(data.get("rateLimit"), dict)
                    else None
                )
                suffix = f" Thử lại sau {retry_after} giây." if retry_after else " Hãy thử lại sau."
                raise CanBoSoAPIError("CanBoSo đang giới hạn tần suất." + suffix)

            if response.status_code >= 400 or data.get("success") is False:
                # Có HTTP response rõ ràng => request đã bị từ chối, caller có thể refund.
                raise CanBoSoAPIError(self._error_message(data, response.status_code))

            return data

        if is_purchase:
            raise CanBoSoUnknownResultError("Không xác nhận được kết quả mua hàng CanBoSo.") from last_transport_error
        raise CanBoSoAPIError("Không thể kết nối tới CanBoSo.") from last_transport_error

    async def get_products(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if not self.configured:
            return []

        cache_seconds = max(20, min(60, int(settings.catalog_cache_seconds)))
        if (
            not force_refresh
            and self._products_cache
            and time.time() - self._products_loaded_at < cache_seconds
        ):
            return self._products_cache

        async with self._products_lock:
            if (
                not force_refresh
                and self._products_cache
                and time.time() - self._products_loaded_at < cache_seconds
            ):
                return self._products_cache

            data = await self._request(
                "GET",
                self.PRODUCTS_PATH,
                params={"key": self.api_key},
            )
            products = data.get("products") or []
            if not isinstance(products, list):
                raise CanBoSoAPIError("CanBoSo /products không trả về danh sách sản phẩm.")

            self.last_wallet_currency = str(data.get("walletCurrency") or "").upper()
            self.last_bot_source = str(data.get("botSource") or "")
            self._products_cache = [item for item in products if isinstance(item, dict)]
            self._products_loaded_at = time.time()
            return self._products_cache

    async def get_balance(self) -> dict[str, Any]:
        return await self._request(
            "GET",
            self.BALANCE_PATH,
            params={"key": self.api_key},
        )

    async def find_product(self, product_id: str, *, force_refresh: bool = False) -> dict[str, Any] | None:
        target = str(product_id or "").strip()
        if not target:
            return None
        products = await self.get_products(force_refresh=force_refresh)
        for product in products:
            pid = str(product.get("_id") or product.get("product_id") or "")
            if pid == target:
                return product
        return None

    @staticmethod
    def source_price_vnd(product: dict[str, Any]) -> int:
        """Chuẩn hóa giá vốn về VND để Pricing/Profit Guard dùng cùng đơn vị.

        - VND wallet: walletPricing là số tiền bị trừ ở ví VND.
        - USD wallet: ưu tiên trường pricing VND mà API trả cùng sản phẩm; nếu thiếu
          mới quy đổi walletPricing bằng tỷ giá SmartOps hiện tại.
        """
        currency = str(product.get("walletCurrency") or "VND").upper()
        try:
            wallet_price = float(product.get("walletPricing") or 0)
        except (TypeError, ValueError):
            wallet_price = 0.0
        try:
            vnd_price = float(product.get("pricing") or 0)
        except (TypeError, ValueError):
            vnd_price = 0.0

        if currency == "VND":
            value = wallet_price or vnd_price
            return max(0, int(round(value)))
        if vnd_price > 0:
            return max(0, int(round(vnd_price)))
        return max(0, int(round(wallet_price * max(1, get_usd_to_vnd_rate()))))

    async def purchase(
        self,
        *,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        customer_email: str | None = None,
        slot_months: int | None = None,
    ) -> dict[str, Any]:
        if not self.purchase_enabled:
            raise CanBoSoAPIError(
                "Mua hàng CanBoSo đang bị tắt. Kiểm tra CANBOSO_PURCHASE_ENABLED."
            )

        payload: dict[str, Any] = {
            "key": self.api_key,
            "product_id": str(product_id),
        }
        if customer_email:
            payload["customer_email"] = str(customer_email).strip()
        if slot_months:
            payload["slot_months"] = int(slot_months)
        # Slot dùng quantity=1; sản phẩm thường có thể mua nhiều.
        payload["quantity"] = max(1, int(quantity))

        return await self._request(
            "POST",
            self.PURCHASE_PATH,
            json=payload,
            is_purchase=True,
            idempotency_key=idempotency_key,
        )


canboso_service = CanBoSoService()
