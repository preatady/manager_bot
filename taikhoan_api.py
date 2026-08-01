import os
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env")

BASE_URL = os.getenv(
    "TAIKHOAN_BASE_URL",
    "https://taikhoan.app/api/partner",
).rstrip("/")
API_KEY = os.getenv("TAIKHOAN_API_KEY", "")


class TaiKhoanAPIError(Exception):
    pass


def _headers() -> dict[str, str]:
    if not API_KEY:
        raise TaiKhoanAPIError("Không tìm thấy TAIKHOAN_API_KEY trong file .env")
    return {"X-API-Key": API_KEY, "Accept": "application/json"}


async def get_products() -> list[dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=25, headers=_headers()) as client:
            response = await client.get(f"{BASE_URL}/products")
    except httpx.HTTPError as exc:
        raise TaiKhoanAPIError("Không thể kết nối tới taikhoan.app") from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise TaiKhoanAPIError("taikhoan.app trả dữ liệu không hợp lệ") from exc

    if response.status_code >= 400 or not data.get("success"):
        raise TaiKhoanAPIError(
            str(data.get("message") or data.get("error") or f"HTTP {response.status_code}")
        )

    result: list[dict[str, Any]] = []
    for raw in data.get("products", []):
        if not isinstance(raw, dict):
            continue
        product = dict(raw)
        product_id = str(raw.get("public_id") or raw.get("id") or "")
        product["_id"] = product_id
        product["product_name"] = str(raw.get("name") or "Sản phẩm")
        product["source_price_vnd"] = int(float(raw.get("price") or raw.get("base_price") or 0))
        product["source_price_usd"] = float(raw.get("price_usdt") or raw.get("base_price_usdt") or 0)
        product["available"] = int(raw.get("stock") or 0)
        product["slotProductType"] = "account"
        product["requiresCustomerEmail"] = False
        result.append(product)
    return result


async def get_balance() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=20, headers=_headers()) as client:
        response = await client.get(f"{BASE_URL}/balance")
    data = response.json()
    if response.status_code >= 400 or not data.get("success"):
        raise TaiKhoanAPIError(str(data.get("message") or data.get("error") or "Lỗi balance"))
    return data
