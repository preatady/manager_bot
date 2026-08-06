from __future__ import annotations

import json
import re
from typing import Any

from app.config import settings
from app.admin.repository import is_customer_blocked
from app.database import (
    complete_order,
    refund_order,
    reserve_order_and_balance,
)
from app.services.canboso_service import (
    CanBoSoAPIError,
    CanBoSoUnknownResultError,
    canboso_service,
)
from app.services.datammo_service import (
    DataMmoAPIError,
    DataMmoUnknownResultError,
    datammo_service,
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


COMPLETED_STATUSES = {"COMPLETED", "SUCCESS", "DELIVERED", "DONE"}
FAILED_STATUSES = {"FAILED", "CANCELLED", "CANCELED", "REJECTED", "REFUNDED", "EXPIRED"}


def _public_error_text(value: Any) -> str:
    """Ẩn tên provider/thuật ngữ kỹ thuật khỏi lỗi gửi cho khách."""
    text = str(value or "").strip()
    if not text:
        return "Không thể hoàn tất giao dịch."
    text = re.sub(r"(?i)\bDataMmo\b", "hệ thống", text)
    text = re.sub(r"(?i)\bCanBoSo\b", "hệ thống", text)
    text = re.sub(r"(?i)\btaikhoan\.app\b", "hệ thống", text)
    text = re.sub(r"(?i)\bPartner API\b", "hệ thống", text)
    text = re.sub(r"(?i)\bprovider\b", "hệ thống", text)
    text = re.sub(r"(?i)\bsource\b", "hệ thống", text)
    text = re.sub(r"(?i)giá nguồn", "giá nhập", text)
    text = re.sub(r"(?i)trạng thái nguồn", "trạng thái xử lý", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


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

    payload = data.get("data")
    if isinstance(payload, dict):
        for key in ("order_code", "orderCode", "code", "id"):
            if payload.get(key):
                return str(payload[key])
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        for key in ("order_code", "orderCode", "code", "id"):
            if payload[0].get(key):
                return str(payload[0][key])

    for key in ("order_code", "orderCode", "code", "id"):
        if data.get(key):
            return str(data[key])
    return ""


def _delivery_candidates(value: Any) -> list[Any]:
    """Tìm dữ liệu giao hàng trong response của nhiều provider."""
    candidates: list[Any] = []
    delivery_keys = {
        "items", "accounts", "products", "delivered", "delivery",
        "credentials", "codes", "content", "product_data", "productData",
        "deliveredContent", "delivered_content", "deliveredAccounts",
    }

    def walk(node: Any, *, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth=depth + 1)
            return
        if not isinstance(node, dict):
            return
        for key, child in node.items():
            if key in delivery_keys and child not in (None, "", [], {}):
                if isinstance(child, list):
                    candidates.extend(child)
                else:
                    candidates.append(child)
            elif isinstance(child, (dict, list)):
                walk(child, depth=depth + 1)

    walk(value)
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
        ("user", "Tài khoản"), ("username", "Tên đăng nhập"), ("email", "Email"),
        ("password", "Mật khẩu"), ("pass", "Mật khẩu"), ("verifyEmail", "Email xác minh"),
        ("code", "Mã"), ("key", "Key"), ("token", "Token"), ("link", "Link"),
        ("value", "Dữ liệu"), ("content", "Dữ liệu"),
    ]
    for key, label in preferred:
        value = item.get(key)
        if value not in (None, ""):
            lines.append(f"• {label}: <code>{escape_html(value)}</code>")

    if not lines:
        for key, value in item.items():
            if value in (None, "", [], {}):
                continue
            if isinstance(value, (str, int, float, bool)):
                lines.append(
                    f"• {escape_html(key)}: <code>{escape_html(value)}</code>"
                )
            elif isinstance(value, dict):
                # deliveredContent thường là object key-value.
                for nested_key, nested_value in value.items():
                    if nested_value not in (None, "", [], {}):
                        lines.append(
                            f"• {escape_html(nested_key)}: "
                            f"<code>{escape_html(nested_value)}</code>"
                        )
    return lines


def format_delivery(data: dict[str, Any]) -> tuple[str, str]:
    items = _delivery_candidates(data)

    lines = ["✅ <b>THANH TOÁN THÀNH CÔNG</b>", ""]

    if items:
        lines.extend(["🔐 <b>Thông tin sản phẩm:</b>"])
        for index, item in enumerate(items, start=1):
            lines.extend(_format_item(item, index))
        lines.extend([
            "",
            "⚠️ Hãy lưu lại thông tin ngay và không chia sẻ cho người khác.",
        ])
        return "completed", "\n".join(lines)

    lines.extend([
        "",
        "Đơn hàng đã được ghi nhận. Nếu sản phẩm chưa được trả ngay, "
        "vui lòng kiểm tra lại trong mục Đơn hàng hoặc liên hệ hỗ trợ.",
    ])
    return "completed", "\n".join(lines)


def evaluate_canboso_response(response: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa PurchaseResponse của CanBoSo sang trạng thái nội bộ SmartOps."""
    order_code = str(response.get("orderCode") or "")
    order_type = str(response.get("orderType") or "").lower()
    manual_status = str(response.get("manualSlotStatus") or "").lower()
    auto_completed = response.get("autoCompleted")
    invite_status = str(response.get("workspaceInviteStatus") or "").lower()
    invite_error = str(response.get("inviteError") or "").strip()

    # Catalog slot của CanBoSo là đơn manual: API chỉ xác nhận đã thanh toán/chờ seller.
    # Không tự đánh dấu hoàn thành vì Swagger không có endpoint query order để reconcile.
    if order_type == "manual_slot" or (manual_status and auto_completed is False):
        provider_status = ":".join(part for part in (str(response.get("status") or "paid"), manual_status) if part)
        text = (
            "🕐 <b>ĐƠN ĐANG ĐƯỢC XỬ LÝ</b>\n\n"
            "Đơn hàng đã được ghi nhận và thanh toán ở hệ thống nguồn. "
            "Sản phẩm dạng slot đang chờ xử lý thủ công.\n\n"
            "Bạn không cần mua lại. Khi có kết quả, quản trị viên sẽ cập nhật đơn hàng."
        )
        return {
            "status": "processing",
            "provider_status": provider_status or "PAID:WAITING_SELLER",
            "source_order_code": order_code,
            "delivery_text": text,
            "error": None,
        }

    # ChatGPT Business Slot tự động: response thành công có trạng thái invite.
    if response.get("workspaceInviteStatus") is not None:
        if invite_error:
            text = (
                "🕐 <b>ĐƠN ĐANG ĐƯỢC KIỂM TRA</b>\n\n"
                "Hệ thống nguồn đã ghi nhận giao dịch nhưng lời mời workspace cần được kiểm tra thêm. "
                "Bạn không cần mua lại."
            )
            return {
                "status": "processing",
                "provider_status": f"INVITE:{invite_status or 'unknown'}",
                "source_order_code": order_code,
                "delivery_text": text,
                "error": invite_error,
            }

        lines = ["✅ <b>THANH TOÁN THÀNH CÔNG</b>", ""]
        email = response.get("customerEmail")
        months = response.get("slotMonths")
        if email:
            lines.append(f"📧 Email: <code>{escape_html(email)}</code>")
        if months:
            lines.append(f"📆 Thời hạn: <b>{escape_html(months)} tháng</b>")
        lines.append(f"📨 Trạng thái lời mời: <b>{escape_html(invite_status or 'đã gửi')}</b>")
        return {
            "status": "completed",
            "provider_status": f"INVITE:{invite_status or 'sent'}",
            "source_order_code": order_code,
            "delivery_text": "\n".join(lines),
            "error": None,
        }

    status, delivery_text = format_delivery(response)
    return {
        "status": status,
        "provider_status": "COMPLETED",
        "source_order_code": order_code,
        "delivery_text": delivery_text,
        "error": None,
    }


def _datammo_orders(response: dict[str, Any]) -> list[dict[str, Any]]:
    payload = response.get("data")
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        return [payload]
    order = response.get("order")
    if isinstance(order, dict):
        return [order]
    return []


def evaluate_datammo_response(response: dict[str, Any]) -> dict[str, Any]:
    orders = _datammo_orders(response)
    if not orders:
        raise DataMmoAPIError("Không nhận được thông tin đơn hàng.")

    order_ids = [str(item.get("id")) for item in orders if item.get("id")]
    statuses = [str(item.get("status") or "UNKNOWN").upper() for item in orders]
    failed = [status for status in statuses if status in FAILED_STATUSES]
    all_completed = bool(statuses) and all(status in COMPLETED_STATUSES for status in statuses)
    has_delivery = bool(_delivery_candidates({"data": orders}))

    if failed:
        return {
            "status": "failed",
            "provider_status": ",".join(statuses),
            "order_ids": order_ids,
            "delivery_text": None,
            "error": f"Đơn hàng bị từ chối với trạng thái {', '.join(failed)}.",
        }

    if all_completed and has_delivery:
        status, delivery_text = format_delivery({"data": orders, "message": response.get("message")})
        return {
            "status": status,
            "provider_status": ",".join(statuses),
            "order_ids": order_ids,
            "delivery_text": delivery_text,
            "error": None,
        }

    pending_text = (
        "🕐 <b>ĐƠN ĐANG ĐƯỢC XỬ LÝ</b>\n\n"
        "Đơn hàng đã được ghi nhận. Bot sẽ tự kiểm tra và gửi thông tin sản phẩm "
        "ngay khi xử lý hoàn tất."
    )
    return {
        "status": "processing",
        "provider_status": ",".join(statuses),
        "order_ids": order_ids,
        "delivery_text": pending_text,
        "error": None,
    }


def _json_order_ids(order_ids: list[str]) -> str:
    return json.dumps([str(item) for item in order_ids if str(item)], ensure_ascii=False)


def parse_provider_order_ids(raw: Any) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        value = json.loads(text)
        if isinstance(value, list):
            return [str(item) for item in value if str(item)]
    except (TypeError, ValueError):
        pass
    return [item.strip() for item in text.split(",") if item.strip()]


async def purchase_for_user(
    *,
    telegram_id: int,
    product: dict[str, Any],
    quantity: int,
    customer_email: str | None,
    slot_months: int | None,
) -> dict[str, Any]:
    if is_customer_blocked(telegram_id):
        raise OrderError("Tài khoản của bạn đang tạm khóa giao dịch. Vui lòng liên hệ hỗ trợ.")

    quantity = max(1, int(quantity))
    if product.get("type") == "slot":
        quantity = 1

    total_vnd = calculate_total(product, quantity, slot_months)
    order_code = make_order_code()
    idempotency_key = make_idempotency_key(order_code)
    provider = str(product.get("provider") or "taikhoan")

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
            provider=provider,
            external_product_id=str(product.get("external_product_id") or product["id"]),
            external_variant_id=(str(product.get("external_variant_id") or "") or None),
        )
    except ValueError as exc:
        raise OrderError(str(exc)) from exc

    order_id = int(order["id"])

    if provider == "canboso":
        try:
            external_product_id = str(product.get("external_product_id") or "")
            if not external_product_id:
                raise CanBoSoAPIError("Sản phẩm chưa có mã CanBoSo hợp lệ.")

            # Revalidate ngay trước khi mua. CanBoSo giới hạn products 10 req/phút,
            # purchase 5 req/phút nên 1 lần kiểm tra/mua vẫn nằm trong quota.
            remote = await canboso_service.find_product(external_product_id, force_refresh=True)
            if not remote:
                raise CanBoSoAPIError("Sản phẩm không còn tồn tại trên hệ thống nguồn.")

            wallet_currency = str(remote.get("walletCurrency") or "VND").upper()
            if wallet_currency == "USD" and not settings.canboso_allow_usd_wallet:
                raise CanBoSoAPIError(
                    "Key CanBoSo hiện dùng ví USD. Hệ thống đang khóa mua tự động để tránh sai tỷ giá."
                )

            remote_type = str(remote.get("slotProductType") or "account").lower()
            is_slot = bool(remote.get("isSlotProduct")) or remote_type == "slot"
            stats = remote.get("stats") if isinstance(remote.get("stats"), dict) else {}
            try:
                current_stock = int(float(stats.get("available") or 0))
            except (TypeError, ValueError):
                current_stock = 0
            if not is_slot and current_stock < quantity:
                raise CanBoSoAPIError(
                    f"Kho hiện chỉ còn {current_stock} sản phẩm, không đủ số lượng yêu cầu."
                )

            current_source_price = canboso_service.source_price_vnd(remote)
            if current_source_price <= 0:
                raise CanBoSoAPIError("Không xác nhận được giá hiện tại của sản phẩm.")
            if current_source_price > int(product["sale_price_vnd"]):
                raise CanBoSoAPIError(
                    "Giá nhập vừa thay đổi. Đơn đã dừng để tránh phát sinh sai lệch giá."
                )

            response = await canboso_service.purchase(
                product_id=external_product_id,
                quantity=1 if is_slot else quantity,
                idempotency_key=idempotency_key,
                customer_email=customer_email,
                slot_months=slot_months,
            )
            evaluated = evaluate_canboso_response(response)
            source_code = str(evaluated.get("source_order_code") or "")

            complete_order(
                order_id,
                status=str(evaluated["status"]),
                source_order_code=source_code or None,
                provider_order_ids=_json_order_ids([source_code]) if source_code else None,
                provider_status=str(evaluated["provider_status"]),
                delivery_text=str(evaluated["delivery_text"] or ""),
                error_text=str(evaluated.get("error") or "") or None,
            )
            return {
                **order,
                "status": evaluated["status"],
                "delivery_text": evaluated["delivery_text"],
                "source_response": response,
            }

        except CanBoSoUnknownResultError as exc:
            # Purchase có Idempotency-Key và đã retry cùng key một lần nhưng vẫn mất
            # response. Không refund mù vì nguồn có thể đã trừ tiền/giao hàng.
            pending_text = (
                "🕐 <b>ĐƠN ĐANG ĐƯỢC KIỂM TRA</b>\n\n"
                "Kết nối bị gián đoạn sau khi gửi yêu cầu mua. Đơn được giữ ở trạng thái "
                "xử lý để tránh mua trùng hoặc hoàn tiền nhầm.\n\n"
                "Quản trị viên sẽ kiểm tra giao dịch nguồn."
            )
            complete_order(
                order_id,
                status="processing",
                source_order_code=None,
                provider_status="UNKNOWN_RESULT",
                delivery_text=pending_text,
                error_text=str(exc),
            )
            return {**order, "status": "processing", "delivery_text": pending_text}
        except OrderError:
            raise
        except CanBoSoAPIError as exc:
            refund_order(order_id, str(exc))
            raise OrderError(
                "Mua hàng thất bại. Hệ thống đã hoàn lại "
                f"{format_vnd(total_vnd)} vào số dư của bạn. "
                f"Lý do: {_public_error_text(exc)}"
            ) from exc
        except Exception as exc:
            refund_order(order_id, str(exc))
            raise OrderError(
                "Mua hàng thất bại. Hệ thống đã hoàn lại "
                f"{format_vnd(total_vnd)} vào số dư của bạn. "
                f"Lý do: {_public_error_text(exc)}"
            ) from exc

    if provider == "datammo":
        try:
            external_product_id = str(product.get("external_product_id") or "")
            external_variant_id = str(product.get("external_variant_id") or "")
            if not external_product_id or not external_variant_id:
                raise DataMmoAPIError("Sản phẩm chưa đủ dữ liệu để mua tự động.")

            # Revalidate ngay trước khi mua để tránh hết hàng hoặc giá nguồn tăng gây lỗ.
            variant_response = await datammo_service.get_variant(external_variant_id)
            variant = variant_response.get("data") if isinstance(variant_response.get("data"), dict) else {}
            current_stock = int(float(variant.get("stock") or 0))
            current_source_price = int(
                round(float(variant.get("price") or 0) * settings.datammo_price_multiplier)
            )
            if current_stock < quantity:
                raise DataMmoAPIError(
                    f"Kho hiện chỉ còn {current_stock} sản phẩm, không đủ số lượng yêu cầu."
                )
            if current_source_price <= 0:
                raise DataMmoAPIError("Không xác nhận được giá hiện tại của sản phẩm.")
            if current_source_price > int(product["sale_price_vnd"]):
                raise DataMmoAPIError(
                    "Giá nhập vừa thay đổi. Đơn đã dừng để tránh phát sinh sai lệch giá."
                )

            response = await datammo_service.purchase(
                product_id=external_product_id,
                variant_id=external_variant_id,
                quantity=quantity,
                idempotency_key=idempotency_key,
                product_type=str(product.get("type") or "other"),
            )
            evaluated = evaluate_datammo_response(response)
            provider_ids = _json_order_ids(evaluated["order_ids"])
            source_code = evaluated["order_ids"][0] if evaluated["order_ids"] else ""

            if evaluated["status"] == "failed":
                refund_order(order_id, str(evaluated["error"] or "Đơn hàng bị từ chối."))
                raise OrderError(
                    "Mua hàng thất bại. Hệ thống đã hoàn lại "
                    f"{format_vnd(total_vnd)} vào số dư của bạn. "
                    f"Lý do: {_public_error_text(evaluated['error'])}"
                )

            complete_order(
                order_id,
                status=str(evaluated["status"]),
                source_order_code=source_code,
                provider_order_ids=provider_ids,
                provider_status=str(evaluated["provider_status"]),
                delivery_text=str(evaluated["delivery_text"] or ""),
            )
            return {
                **order,
                "status": evaluated["status"],
                "delivery_text": evaluated["delivery_text"],
                "source_response": response,
            }

        except DataMmoUnknownResultError as exc:
            # Không refund ngay: request có thể đã được xử lý ở nguồn. Refund lúc này
            # có thể khiến khách nhận hàng nhưng vẫn được hoàn tiền.
            pending_text = (
                "🕐 <b>ĐƠN ĐANG ĐƯỢC KIỂM TRA</b>\n\n"
                "Kết nối bị gián đoạn sau khi gửi yêu cầu mua. Đơn hàng được giữ ở "
                "trạng thái xử lý để tránh mua trùng hoặc hoàn tiền nhầm.\n\n"
                "Hệ thống sẽ tiếp tục kiểm tra và cập nhật kết quả."
            )
            complete_order(
                order_id,
                status="processing",
                source_order_code=None,
                provider_status="UNKNOWN_RESULT",
                delivery_text=pending_text,
                error_text=str(exc),
            )
            return {**order, "status": "processing", "delivery_text": pending_text}
        except OrderError:
            raise
        except DataMmoAPIError as exc:
            refund_order(order_id, str(exc))
            raise OrderError(
                "Mua hàng thất bại. Hệ thống đã hoàn lại "
                f"{format_vnd(total_vnd)} vào số dư của bạn. "
                f"Lý do: {_public_error_text(exc)}"
            ) from exc
        except Exception as exc:
            refund_order(order_id, str(exc))
            raise OrderError(
                "Mua hàng thất bại. Hệ thống đã hoàn lại "
                f"{format_vnd(total_vnd)} vào số dư của bạn. "
                f"Lý do: {_public_error_text(exc)}"
            ) from exc

    try:
        response = await taikhoan_service.purchase(
            product_id=str(product.get("external_product_id") or product["id"]),
            quantity=quantity,
        )

        if not bool(response.get("success", True)):
            message = response.get("message") or response.get("error") or "Đơn hàng bị từ chối."
            raise TaiKhoanAPIError(str(message))

        source_order_code = _extract_order_code(response)
        delivery_source = response
        if source_order_code and not _delivery_candidates(response):
            try:
                detail = await taikhoan_service.get_order(source_order_code)
                if isinstance(detail, dict):
                    delivery_source = detail
            except Exception:
                delivery_source = response

        status, delivery_text = format_delivery(delivery_source)
        complete_order(
            order_id,
            status=status,
            source_order_code=source_order_code or _extract_order_code(delivery_source),
            provider_status=status.upper(),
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
            "Mua hàng thất bại. Hệ thống đã hoàn lại "
            f"{format_vnd(total_vnd)} vào số dư của bạn. "
            f"Lý do: {_public_error_text(exc)}"
        ) from exc


async def reconcile_datammo_order(order: dict[str, Any]) -> dict[str, Any]:
    """Kiểm tra lại một đơn DataMmo đang chờ và cập nhật database."""
    order_ids = parse_provider_order_ids(order.get("provider_order_ids"))
    if not order_ids:
        return {"changed": False, "notify": False, "reason": "missing_order_ids"}

    remote_orders: list[dict[str, Any]] = []
    for external_id in order_ids:
        response = await datammo_service.get_order(external_id)
        payload = response.get("data")
        if isinstance(payload, dict):
            remote_orders.append(payload)
        elif isinstance(payload, list):
            remote_orders.extend(item for item in payload if isinstance(item, dict))

    evaluated = evaluate_datammo_response({"success": True, "data": remote_orders})
    local_order_id = int(order["id"])

    if evaluated["status"] == "failed":
        refund_order(local_order_id, str(evaluated["error"] or "Đơn hàng thất bại."))
        return {
            "changed": True,
            "notify": True,
            "status": "failed",
            "text": (
                "❌ <b>ĐƠN HÀNG THẤT BẠI</b>\n\n"
                "Hệ thống đã hoàn lại "
                f"<b>{format_vnd(order.get('total_vnd'))}</b> vào số dư của bạn."
            ),
        }

    complete_order(
        local_order_id,
        status=str(evaluated["status"]),
        source_order_code=order_ids[0],
        provider_order_ids=_json_order_ids(order_ids),
        provider_status=str(evaluated["provider_status"]),
        delivery_text=str(evaluated["delivery_text"] or ""),
    )

    was_status = str(order.get("status") or "")
    now_status = str(evaluated["status"])
    return {
        "changed": was_status != now_status or now_status == "completed",
        "notify": now_status == "completed" and was_status != "completed",
        "status": now_status,
        "text": evaluated["delivery_text"],
    }
