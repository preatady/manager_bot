from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.config import settings
from app.database import (
    add_balance,
    add_hot_product,
    list_hot_product_ids,
    list_pending_orders,
    mark_topup_paid,
    remove_hot_product,
    get_brand_icon_map,
    remove_brand_icon,
    set_brand_icon,
)
from app.services.taikhoan_service import taikhoan_service
from app.services.canboso_service import canboso_service
from app.services.datammo_service import datammo_service
from app.services.catalog_service import catalog_service
from app.utils import BRAND_LABELS, escape_html, format_vnd


def is_admin(user_id: int | None) -> bool:
    return bool(
        user_id
        and settings.admin_telegram_id
        and user_id == settings.admin_telegram_id
    )


async def _deny(update: Update) -> None:
    await update.effective_message.reply_text(
        "Bạn không có quyền dùng lệnh quản trị."
    )


async def credit_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if len(context.args) < 2:
        await update.effective_message.reply_text(
            "Cách dùng:\n/credit TELEGRAM_ID SỐ_TIỀN\n"
            "Ví dụ: /credit 123456789 100000"
        )
        return

    try:
        telegram_id = int(context.args[0])
        amount = int(
            "".join(
                char
                for char in context.args[1]
                if char.isdigit() or char == "-"
            )
        )
        new_balance = add_balance(telegram_id, amount)
    except Exception as exc:
        await update.effective_message.reply_text(
            f"Không thể cộng tiền: {exc}"
        )
        return

    await update.effective_message.reply_text(
        f"✅ Đã thay đổi {format_vnd(amount)}.\n"
        f"Số dư mới của {telegram_id}: {format_vnd(new_balance)}"
    )

    try:
        await context.bot.send_message(
            telegram_id,
            (
                f"💰 Số dư của bạn vừa được cập nhật "
                f"{format_vnd(amount)}.\n"
                f"Số dư hiện tại: <b>{format_vnd(new_balance)}</b>"
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


async def approve_topup_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Cách dùng: /duyetnap MÃ_NẠP"
        )
        return

    try:
        request = mark_topup_paid(context.args[0].upper())
    except Exception as exc:
        await update.effective_message.reply_text(
            f"Không thể duyệt: {exc}"
        )
        return

    telegram_id = int(request["telegram_id"])

    await update.effective_message.reply_text(
        f"✅ Đã duyệt {request['request_code']}.\n"
        f"Khách {telegram_id} nhận "
        f"{format_vnd(request['amount_vnd'])}."
    )

    try:
        await context.bot.send_message(
            telegram_id,
            (
                "✅ <b>NẠP TIỀN THÀNH CÔNG</b>\n\n"
                f"Đã cộng: <b>{format_vnd(request['amount_vnd'])}</b>\n"
                f"Số dư mới: <b>{format_vnd(request['new_balance'])}</b>"
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


async def source_balance_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    lines = ["💼 <b>SỐ DƯ NGUỒN HÀNG</b>", ""]

    try:
        data = await taikhoan_service.get_balance()
        lines.append(
            f"• taikhoan.app: <b>{format_vnd(int(data.get('balance') or 0))}</b>"
        )
    except Exception as exc:
        lines.append(f"• taikhoan.app: ❌ {escape_html(exc)}")

    if settings.canboso_configured:
        try:
            data = await canboso_service.get_balance()
            balance_text = str(data.get("balanceText") or "").strip()
            if not balance_text:
                currency = str(data.get("walletCurrency") or "VND").upper()
                amount = data.get("balance") or 0
                balance_text = format_vnd(int(float(amount))) if currency == "VND" else f"{float(amount):,.2f} {currency}"
            extra = ""
            if str(data.get("walletCurrency") or "").upper() == "USD" and data.get("balanceVnd") is not None:
                try:
                    extra = f" (≈ {format_vnd(int(float(data.get('balanceVnd') or 0)))})"
                except (TypeError, ValueError):
                    extra = ""
            lines.append(f"• CanBoSo: <b>{escape_html(balance_text)}</b>{extra}")
        except Exception as exc:
            lines.append(f"• CanBoSo: ❌ {escape_html(exc)}")
    else:
        lines.append("• CanBoSo: <i>Chưa cấu hình key</i>")

    if settings.datammo_configured:
        try:
            data = await datammo_service.get_balance()
            lines.append(
                f"• DataMmo: <b>{format_vnd(int(data.get('balance') or 0))}</b>"
            )
        except Exception as exc:
            lines.append(f"• DataMmo: ❌ {escape_html(exc)}")
    else:
        lines.append("• DataMmo: <i>Chưa cấu hình token</i>")

    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


async def hot_add_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Cách dùng: /hotadd PRODUCT_ID [VỊ_TRÍ]"
        )
        return

    product_id = context.args[0]
    position = int(context.args[1]) if len(context.args) > 1 else 100
    add_hot_product(product_id, position)

    await update.effective_message.reply_text(
        f"✅ Đã thêm sản phẩm hot:\n"
        f"<code>{escape_html(product_id)}</code>",
        parse_mode=ParseMode.HTML,
    )


async def hot_remove_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Cách dùng: /hotremove PRODUCT_ID"
        )
        return

    remove_hot_product(context.args[0])
    await update.effective_message.reply_text(
        "✅ Đã xóa khỏi sản phẩm hot."
    )


async def hot_list_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    ids = list_hot_product_ids()

    if not ids:
        await update.effective_message.reply_text(
            "Chưa cấu hình sản phẩm hot. Bot đang tự chọn."
        )
        return

    text = "🔥 <b>PRODUCT ID ĐANG HOT</b>\n\n" + "\n".join(
        f"• <code>{escape_html(product_id)}</code>"
        for product_id in ids
    )

    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
    )


async def sync_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    catalog_service.clear_cache()

    try:
        products = await catalog_service.get_products(force_refresh=True)
    except Exception as exc:
        await update.effective_message.reply_text(
            f"Đồng bộ thất bại: {exc}"
        )
        return

    await update.effective_message.reply_text(
        f"✅ Đã đồng bộ {len(products)} sản phẩm."
    )


async def pending_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    orders = list_pending_orders()

    if not orders:
        await update.effective_message.reply_text(
            "Không có đơn đang xử lý."
        )
        return

    lines = ["🕐 <b>ĐƠN ĐANG XỬ LÝ</b>", ""]

    for order in orders:
        lines.append(
            f"• #{order['order_code']} — "
            f"{escape_html(order['product_name'])}"
        )

    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )



def _extract_custom_emoji_id(update: Update) -> str | None:
    message = update.effective_message
    if not message or not message.reply_to_message:
        return None

    replied = message.reply_to_message
    entities = list(replied.entities or []) + list(replied.caption_entities or [])

    for entity in entities:
        custom_id = getattr(entity, "custom_emoji_id", None)
        if custom_id:
            return str(custom_id)

    return None


async def set_icon_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Cách dùng:\n"
            "1. Gửi một custom emoji vào bot.\n"
            "2. Reply tin đó bằng: /seticon chatgpt\n\n"
            "Xem slug hỗ trợ bằng /icons"
        )
        return

    brand_slug = context.args[0].strip().lower()

    if brand_slug not in BRAND_LABELS:
        await update.effective_message.reply_text(
            "Slug chưa hỗ trợ. Gửi /icons để xem danh sách."
        )
        return

    custom_emoji_id = _extract_custom_emoji_id(update)

    if not custom_emoji_id:
        await update.effective_message.reply_text(
            "Không tìm thấy custom emoji.\n\n"
            "Hãy gửi một custom emoji, reply đúng tin đó rồi dùng:\n"
            f"/seticon {brand_slug}"
        )
        return

    # Kiểm tra quyền và ID trước khi lưu để tránh làm hỏng toàn bộ menu.
    test_message = None
    try:
        test_message = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="Kiểm tra icon nút...",
            reply_markup=InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton(
                        text=f"{BRAND_LABELS[brand_slug]} · kiểm tra",
                        callback_data="noop",
                        icon_custom_emoji_id=custom_emoji_id,
                    )
                ]]
            ),
        )
    except Exception as exc:
        await update.effective_message.reply_text(
            "Không dùng được custom emoji này trên nút.\n\n"
            "Kiểm tra tài khoản sở hữu bot có Telegram Premium, "
            "custom emoji còn hoạt động và bot đã nâng thư viện.\n\n"
            f"Lỗi: {escape_html(exc)}",
            parse_mode=ParseMode.HTML,
        )
        return

    if test_message:
        try:
            await test_message.delete()
        except Exception:
            pass

    set_brand_icon(brand_slug, custom_emoji_id)

    await update.effective_message.reply_text(
        "✅ Đã gắn custom emoji cho "
        f"<b>{escape_html(BRAND_LABELS[brand_slug])}</b>.\n"
        "Mở lại danh sách sản phẩm để xem.",
        parse_mode=ParseMode.HTML,
    )


async def delete_icon_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Cách dùng: /delicon chatgpt"
        )
        return

    brand_slug = context.args[0].strip().lower()
    removed = remove_brand_icon(brand_slug)

    await update.effective_message.reply_text(
        "✅ Đã xóa icon." if removed else "Hãng này chưa được gắn icon."
    )


async def icons_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user

    if not is_admin(user.id if user else None):
        await _deny(update)
        return

    configured = get_brand_icon_map()
    lines = [
        "🎭 <b>CUSTOM EMOJI THEO HÃNG</b>",
        "",
        "Cách gắn: gửi custom emoji → reply bằng "
        "<code>/seticon chatgpt</code>",
        "",
    ]

    for slug, label in BRAND_LABELS.items():
        status = "✅ Đã gắn" if slug in configured else "— Chưa gắn"
        lines.append(
            f"• <code>{escape_html(slug)}</code> — "
            f"{escape_html(label)} — {status}"
        )

    lines.extend(
        [
            "",
            "Xóa icon: <code>/delicon chatgpt</code>",
        ]
    )

    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )
