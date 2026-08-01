from __future__ import annotations

from typing import Any

from app.config import settings
from app.i18n import normalize_language
from app.services.order_service import calculate_total
from app.services.content_service import render_content
from app.utils import escape_html, format_vnd

STATUS_LABELS = {
    "vi": {"pending":"🕐 Chờ xử lý","purchasing":"🔄 Đang mua","processing":"🕐 Đang xử lý thủ công","completed":"✅ Hoàn tất","failed":"❌ Thất bại / đã hoàn tiền","refunded":"↩️ Đã hoàn tiền"},
    "en": {"pending":"🕐 Pending","purchasing":"🔄 Purchasing","processing":"🕐 Processing","completed":"✅ Completed","failed":"❌ Failed / refunded","refunded":"↩️ Refunded"},
    "zh": {"pending":"🕐 待处理","purchasing":"🔄 购买中","processing":"🕐 处理中","completed":"✅ 已完成","failed":"❌ 失败 / 已退款","refunded":"↩️ 已退款"},
}


def user_home_text(user: dict[str, Any], lang: str = "vi") -> str:
    lang = normalize_language(lang)
    username = f"@{escape_html(user.get('username'))}" if user.get('username') else ("Chưa đặt username" if lang == "vi" else "No username" if lang == "en" else "未设置用户名")
    support = f"@{escape_html(settings.support_username.lstrip('@'))}" if settings.support_username else "-"
    return render_content(
        "start", lang,
        user_name=escape_html(user.get("full_name")),
        telegram_id=user.get("telegram_id"),
        username=username,
        balance=format_vnd(user.get("balance_vnd")),
        support_username=support,
    )


def hot_header_text(count: int, lang: str = "vi") -> str:
    return render_content("hot", lang, hot_count=count)


def categories_text(lang: str = "vi", category_count: int = 0) -> str:
    return render_content("products", lang, category_count=category_count)


def product_list_text(category_name: str, total: int, lang: str = "vi") -> str:
    lang = normalize_language(lang)
    name = escape_html(category_name)
    if lang == "en":
        return f"🛍 <b>{name}</b>\n<b>{total}</b> products available · choose one below 👇"
    if lang == "zh":
        return f"🛍 <b>{name}</b>\n共有 <b>{total}</b> 个商品 · 请在下方选择 👇"
    return f"🛍 <b>{name}</b>\nCó <b>{total}</b> sản phẩm · chọn sản phẩm bên dưới 👇"


def product_detail_text(product: dict[str, Any], quantity: int = 1, lang: str = "vi") -> str:
    """Chi tiết sản phẩm dạng dọc, gọn và dễ quét trên Telegram."""
    lang = normalize_language(lang)
    quantity = max(1, quantity)
    total = int(product["sale_price_vnd"]) * quantity
    stock_value = int(product.get("stock") or 0)
    stock = str(stock_value) if stock_value > 0 else ("Hết hàng" if lang == "vi" else "Out of stock" if lang == "en" else "售罄")

    description = str(product.get("description") or "").strip()
    # Giữ đủ thông tin nhưng chặn message quá dài. Escape để HTML Telegram luôn hợp lệ.
    desc = escape_html(description[:1400]) if description else ""
    icon = product.get("brand_icon", product["category_icon"])
    name = escape_html(product["name"])
    brand = escape_html(product.get("brand_name", product["category_name"]))
    price = format_vnd(product["sale_price_vnd"])
    total_text = format_vnd(total)

    if lang == "en":
        lines = [
            f"{icon} <b>{name}</b>",
            f"<i>{brand}</i>",
            "",
            f"📦 Stock: <b>{stock}</b>",
            f"💵 Price: <b>{price}</b>",
            f"➕ Qty: <b>{quantity}</b>",
            f"🧾 Total: <b>{total_text}</b>",
        ]
        if product.get("requires_email"):
            lines.append("📧 Recipient email required.")
        if product.get("requires_slot_months"):
            lines.append("📆 Price depends on selected duration.")
        if product.get("manual_input_type"):
            lines.append("⚠️ Recipient information is required; automatic purchase is disabled.")
        if desc:
            lines += ["", f"<blockquote>📝 <b>Information:</b>\n{desc}</blockquote>"]
        return "\n".join(lines)

    if lang == "zh":
        lines = [
            f"{icon} <b>{name}</b>",
            f"<i>{brand}</i>",
            "",
            f"📦 库存：<b>{stock}</b>",
            f"💵 价格：<b>{price}</b>",
            f"➕ 数量：<b>{quantity}</b>",
            f"🧾 合计：<b>{total_text}</b>",
        ]
        if product.get("requires_email"):
            lines.append("📧 需要填写接收邮箱。")
        if product.get("requires_slot_months"):
            lines.append("📆 价格根据选择的时长计算。")
        if product.get("manual_input_type"):
            lines.append("⚠️ 该商品需要收件人信息，暂时关闭自动购买。")
        if desc:
            lines += ["", f"<blockquote>📝 <b>商品信息：</b>\n{desc}</blockquote>"]
        return "\n".join(lines)

    lines = [
        f"{icon} <b>{name}</b>",
        f"<i>{brand}</i>",
        "",
        f"📦 Kho: <b>{stock}</b>",
        f"💵 Giá: <b>{price}</b>",
        f"➕ SL: <b>{quantity}</b>",
        f"🧾 Tạm tính: <b>{total_text}</b>",
    ]
    if product.get("requires_email"):
        lines.append("📧 Cần nhập email nhận sản phẩm.")
    if product.get("requires_slot_months"):
        lines.append("📆 Giá được tính theo số tháng đã chọn.")
    if product.get("manual_input_type"):
        lines.append("⚠️ Sản phẩm cần thông tin người nhận; bot tạm khóa mua tự động.")
    if desc:
        lines += ["", f"<blockquote>📝 <b>Thông tin:</b>\n{desc}</blockquote>"]
    return "\n".join(lines)


def confirm_order_text(*, user: dict[str, Any], product: dict[str, Any], quantity: int, customer_email: str | None, slot_months: int | None, lang: str = "vi") -> str:
    lang=normalize_language(lang); total=calculate_total(product,quantity,slot_months); name=escape_html(product['name']); balance=format_vnd(user.get('balance_vnd'))
    if lang=='en':
        lines=["🧾 <b>CONFIRM ORDER</b>","",f"📦 Product: <b>{name}</b>",f"➕ Quantity: <b>{quantity}</b>"]
        if slot_months: lines.append(f"📆 Duration: <b>{slot_months} months</b>")
        if customer_email: lines.append(f"📧 Email: <code>{escape_html(customer_email)}</code>")
        lines += [f"💰 Total: <b>{format_vnd(total)}</b>",f"💳 Current balance: <b>{balance}</b>","","Tap <b>Confirm purchase</b> to continue."]; return "\n".join(lines)
    if lang=='zh':
        lines=["🧾 <b>确认订单</b>","",f"📦 商品：<b>{name}</b>",f"➕ 数量：<b>{quantity}</b>"]
        if slot_months: lines.append(f"📆 时长：<b>{slot_months} 个月</b>")
        if customer_email: lines.append(f"📧 邮箱：<code>{escape_html(customer_email)}</code>")
        lines += [f"💰 合计：<b>{format_vnd(total)}</b>",f"💳 当前余额：<b>{balance}</b>","","点击 <b>确认购买</b> 继续。"] ; return "\n".join(lines)
    lines=["🧾 <b>XÁC NHẬN ĐƠN HÀNG</b>","",f"📦 Sản phẩm: <b>{name}</b>",f"➕ Số lượng: <b>{quantity}</b>"]
    if slot_months: lines.append(f"📆 Thời hạn: <b>{slot_months} tháng</b>")
    if customer_email: lines.append(f"📧 Email: <code>{escape_html(customer_email)}</code>")
    lines += [f"💰 Thành tiền: <b>{format_vnd(total)}</b>",f"💳 Số dư hiện tại: <b>{balance}</b>","","Bấm <b>Xác nhận mua</b> để trừ số dư và lấy sản phẩm."]; return "\n".join(lines)


def orders_text(count: int, lang: str = "vi") -> str:
    return render_content("orders", lang, order_count=count)


def order_detail_text(order: dict[str, Any], lang: str = "vi") -> str:
    lang=normalize_language(lang); status=STATUS_LABELS[lang].get(str(order.get('status')),str(order.get('status'))); code=escape_html(order.get('order_code')); name=escape_html(order.get('product_name'))
    if lang=='en': labels=("ORDER DETAILS","Order code","Product","Quantity","Total","Status","Email","Source order")
    elif lang=='zh': labels=("订单详情","订单号","商品","数量","合计","状态","邮箱","来源订单")
    else: labels=("CHI TIẾT ĐƠN HÀNG","Mã đơn","Sản phẩm","Số lượng","Thành tiền","Trạng thái","Email","Mã xử lý")
    lines=[f"🧾 <b>{labels[0]}</b>","",f"• {labels[1]}: <code>{code}</code>",f"• {labels[2]}: <b>{name}</b>",f"• {labels[3]}: <b>{order.get('quantity')}</b>",f"• {labels[4]}: <b>{format_vnd(order.get('total_vnd'))}</b>",f"• {labels[5]}: <b>{escape_html(status)}</b>"]
    if order.get('customer_email'): lines.append(f"• {labels[6]}: <code>{escape_html(order.get('customer_email'))}</code>")
    if order.get('source_order_code'): lines.append(f"• {labels[7]}: <code>{escape_html(order.get('source_order_code'))}</code>")
    if order.get('error_text'): lines.extend(["",f"⚠️ {escape_html(order.get('error_text'))}"])
    if order.get('delivery_text'): lines.extend(["",str(order.get('delivery_text'))])
    return "\n".join(lines)
