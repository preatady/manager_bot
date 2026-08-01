from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class TaiKhoanAPIError(RuntimeError):
    pass


class TaiKhoanService:
    def __init__(self) -> None:
        self.base_url = settings.taikhoan_base_url.rstrip("/")
        self.api_key = settings.taikhoan_api_key

    def _require_key(self) -> None:
        if not self.api_key:
            raise TaiKhoanAPIError(
                "Chưa cấu hình TAIKHOAN_API_KEY trong file .env."
            )

    def _headers(self) -> dict[str, str]:
        self._require_key()
        return {
            "X-API-Key": self.api_key,
            "Accept": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        timeout = httpx.Timeout(30.0, connect=15.0)

        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=timeout,
                headers=self._headers(),
            ) as client:
                response = await client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise TaiKhoanAPIError("taikhoan.app phản hồi quá chậm.") from exc
        except httpx.HTTPError as exc:
            raise TaiKhoanAPIError("Không thể kết nối tới taikhoan.app.") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise TaiKhoanAPIError(
                f"API trả dữ liệu không hợp lệ (HTTP {response.status_code})."
            ) from exc

        if not isinstance(data, dict):
            raise TaiKhoanAPIError("API không trả về JSON object.")

        if response.status_code == 429:
            raise TaiKhoanAPIError(
                data.get("message")
                or "API đang giới hạn tần suất. Hãy thử lại sau."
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
            raise TaiKhoanAPIError(str(message))

        return data

    async def get_products(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/products")
        products = data.get("products") or []
        if not isinstance(products, list):
            raise TaiKhoanAPIError("API products không trả về danh sách sản phẩm.")
        return [item for item in products if isinstance(item, dict)]

    async def get_balance(self) -> dict[str, Any]:
        return await self._request("GET", "/balance")

    async def get_me(self) -> dict[str, Any]:
        return await self._request("GET", "/me")

    async def get_orders(self, *, page: int = 1, per_page: int = 20) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/orders",
            params={"page": page, "per_page": per_page},
        )

    async def get_order(self, order_code: str) -> dict[str, Any]:
        return await self._request("GET", f"/orders/{order_code}")

    async def purchase(
        self,
        *,
        product_id: str,
        quantity: int,
        **_: Any,
    ) -> dict[str, Any]:
        # Docs chính thức của taikhoan.app chỉ yêu cầu product_id + quantity.
        payload = {
            "product_id": product_id,
            "quantity": max(1, int(quantity)),
        }
        return await self._request("POST", "/buy", json=payload)


taikhoan_service = TaiKhoanService()
