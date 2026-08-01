from __future__ import annotations

from typing import Any

from app.database import (
    complete_order,
    refund_order,
    reserve_order_and_balance,
)
from app.services.taikhoan_service import TaiKhoanAPIError, taikhoan_service
from app.utils import (
    escape_html,
    format_vnd,
    make_idempotency_key,
    make_order_code,
)


class OrderError(RuntimeError):
    pass


def calculate_total(
    product: dict[str, Any],
    quantity: int,
    slot_months: int | None,
) -> int:
    multiplier = (
        slot_months
        if product.get("requires_slot_months") and slot_months
        else quantity
    )
    return int(product["sale_price_vnd"]) * int(multiplier)


def _extract_order_code(data: dict[str, Any]) -> str:
    order = data.get("order")
    if isinstance(order, dict):
        for key in ("order_code", "orderCode", "code", "id"):
            if order.get(key):
                return str(order[key])

    for key in ("order_code", "orderCode", "code", "id"):
        if data.get(key):
            return str(data[key])
    return ""


def _delivery_candidates(data: dict[str, Any]) -> list[Any]:
    candidates: list[Any] = []
    containers = [data]
    for key in ("data", "order", "result"):
        value = data.get(key)
        if isinstance(value, dict):
            containers.append(value)

    for container in containers:
        for key in (
            "items", "accounts", "products", "delivered", "delivery",
            "credentials", "codes", "content", "product_data", "productData"
        ):
            value = container.get(key)
            if value not in (None, "", [], {}):
                if isinstance(value, list):
                    candidates.extend(value)
                else:
                    candidates.append(value)
    return candidates


def _format_item(item: Any, index: int) -> list[str]:
    if isinstance(item, str):
        return [f"• <code>{escape_html(item)}</code>"]

    if not isinstance(item, dict):
        return [f"• <code>{escape_html(item)}</code>"]

    lines: list[str] = []
    if index > 1:
        lines.append("")

    preferred = [
        ("user", "User"), ("username", "Username"), ("email", "Email"),
        ("password", "Password"), ("pass", "Password"), ("code", "Code"),
        ("key", "Key"), ("token", "Token"), ("link", "Link"),
        ("value", "Dữ liệu"), ("content", "Dữ liệu"),
    ]
    used: set[str] = set()
    for key, label in preferred:
        value = item.get(key)
        if value not in (None, ""):
            lines.append(f"• {label}: <code>{escape_html(value)}</code>")
            used.add(key)

    # Nếu API trả field lạ, vẫn giao cho khách thay vì làm mất dữ liệu.
    if not lines:
        for key, value in item.items():
            if value in (None, "", [], {}):
                continue
            if isinstance(value, (str, int, float, bool)):
                lines.append(
                    f"• {escape_html(key)}: <code>{escape_html(value)}</code>"
                )
    return lines


def format_delivery(data: dict[str, Any]) -> tuple[str, str]:
    source_order_code = _extract_order_code(data)
    items = _delivery_candidates(data)

    lines = ["✅ <b>THANH TOÁN THÀNH CÔNG</b>", ""]
    if source_order_code:
        lines.append(
            f"🧾 Mã nguồn: <code>{escape_html(source_order_code)}</code>"
        )

    if items:
        lines.extend(["", "🔐 <b>Thông tin sản phẩm:</b>"])
        for index, item in enumerate(items, start=1):
            lines.extend(_format_item(item, index))
        lines.extend([
            "",
            "⚠️ Hãy lưu lại thông tin ngay và không chia sẻ cho người khác.",
        ])
        return "completed", "\n".join(lines)

    message = data.get("message") or data.get("status")
    if message:
        lines.extend(["", f"📌 {escape_html(message)}"])

    lines.extend([
        "",
        "Hệ thống nguồn đã tạo đơn thành công. Nếu sản phẩm chưa được trả ngay, "
        "hãy kiểm tra lịch sử đơn hoặc liên hệ hỗ trợ.",
    ])
    return "completed", "\n".join(lines)


async def purchase_for_user(
    *,
    telegram_id: int,
    product: dict[str, Any],
    quantity: int,
    customer_email: str | None,
    slot_months: int | None,
) -> dict[str, Any]:
    quantity = max(1, int(quantity))
    if product.get("type") == "slot":
        quantity = 1

    total_vnd = calculate_total(product, quantity, slot_months)
    order_code = make_order_code()
    idempotency_key = make_idempotency_key(order_code)

    try:
        order = reserve_order_and_balance(
            order_code=order_code,
            telegram_id=telegram_id,
            product_id=product["id"],
            product_name=product["name"],
            quantity=quantity,
            slot_months=slot_months,
            customer_email=customer_email,
            unit_price_vnd=int(product["sale_price_vnd"]),
            total_vnd=total_vnd,
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise OrderError(str(exc)) from exc

    order_id = int(order["id"])

    try:
        response = await taikhoan_service.purchase(
            product_id=product["id"],
            quantity=quantity,
        )

        if not bool(response.get("success", True)):
            message = (
                response.get("message")
                or response.get("error")
                or "taikhoan.app từ chối đơn hàng."
            )
            raise TaiKhoanAPIError(str(message))

        source_order_code = _extract_order_code(response)
        delivery_source = response

        # Một số API tạo đơn trước rồi trả dữ liệu giao hàng ở endpoint chi tiết.
        # Nếu /buy chưa có dữ liệu, thử đọc lại đơn một lần bằng order_code.
        if source_order_code and not _delivery_candidates(response):
            try:
                detail = await taikhoan_service.get_order(source_order_code)
                if isinstance(detail, dict):
                    delivery_source = detail
            except Exception:
                # Đơn /buy đã thành công; lỗi đọc chi tiết không được refund nhầm.
                delivery_source = response

        status, delivery_text = format_delivery(delivery_source)
        complete_order(
            order_id,
            status=status,
            source_order_code=source_order_code or _extract_order_code(delivery_source),
            delivery_text=delivery_text,
        )

        return {
            **order,
            "status": status,
            "delivery_text": delivery_text,
            "source_response": response,
        }

    except Exception as exc:
        refund_order(order_id, str(exc))
        raise OrderError(
            "Mua hàng thất bại, hệ thống đã hoàn lại "
            f"{format_vnd(total_vnd)} vào số dư của bạn. Lỗi: {exc}"
        ) from exc
