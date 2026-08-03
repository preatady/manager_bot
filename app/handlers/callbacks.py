from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.commands.orders import send_orders, show_order_detail
from app.commands.icon_packs import handle_icon_pack_callback
from app.commands.products import (
    send_categories,
    send_hot_products,
    show_category,
    show_product_detail,
)
from app.commands.start import send_home, set_language_and_open_home
from app.commands.topup import topup_button
from app.database import get_user, get_user_language
from app.keyboards import confirm_order_keyboard, month_keyboard
from app.services.catalog_service import catalog_service
from app.services.message_service import (
    begin_screen,
    delete_trigger_message,
    forget_message,
    send_screen_text,
    send_temporary_notice,
    track_callback_message,
)
from app.services.order_service import OrderError, purchase_for_user
from app.utils import valid_email
from app.views import confirm_order_text


logger = logging.getLogger(__name__)


async def callback_router(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    if not query:
        return

    data = query.data or ""
    user = update.effective_user

    if data == "noop":
        await query.answer()
        return

    if data.startswith("iconpack:"):
        await handle_icon_pack_callback(update, context)
        return

    await query.answer()

    try:
        if data.startswith("lang:"):
            _, language_code = data.split(":", 1)
            await set_language_and_open_home(update, context, language_code)
            return

        if data == "home":
            await send_home(update, context, edit=True)
            return

        if data == "hot":
            await send_hot_products(update, context, edit=True)
            return

        if data == "categories":
            await send_categories(update, context, edit=True)
            return

        if data == "topup":
            await topup_button(update, context)
            return

        if data == "orders":
            await send_orders(update, context, edit=True)
            return

        if data.startswith("cat:"):
            _, category, page_text = data.split(":", 2)
            await show_category(update, context, category, int(page_text))
            return

        if data.startswith("pd:"):
            _, token = data.split(":", 1)
            context.user_data.pop("pending_purchase", None)
            context.user_data.pop("confirmed_purchase", None)
            await show_product_detail(update, context, token, quantity=1)
            return

        if data.startswith("qty:"):
            _, token, quantity_text = data.split(":", 2)
            await show_product_detail(
                update,
                context,
                token,
                quantity=int(quantity_text),
            )
            return

        if data.startswith("unsupported:"):
            _, token = data.split(":", 1)
            product = await catalog_service.get_product(token)
            label = product.get("manual_input_type") if product else ""
            await query.answer(
                "Sản phẩm này cần thêm thông tin người nhận và chưa hỗ trợ mua tự động"
                + (f" ({label})." if label else "."),
                show_alert=True,
            )
            return

        if data.startswith("buy:"):
            _, token, quantity_text = data.split(":", 2)
            product = await catalog_service.get_product(token)

            if not product:
                await query.answer("Không tìm thấy sản phẩm.", show_alert=True)
                return

            if not product.get("auto_purchase_supported", True):
                await query.answer(
                    "Sản phẩm này cần thêm thông tin người nhận và chưa hỗ trợ mua tự động.",
                    show_alert=True,
                )
                return

            if product["stock"] <= 0:
                await query.answer("Sản phẩm đang hết hàng.", show_alert=True)
                return

            quantity = max(1, int(quantity_text))

            if product.get("requires_slot_months"):
                await query.edit_message_text(
                    "📆 <b>CHỌN THỜI HẠN</b>\n\nChọn thời hạn bạn muốn mua:",
                    parse_mode=ParseMode.HTML,
                    reply_markup=month_keyboard(product, quantity, get_user_language(user.id) if user else "vi"),
                )
                await track_callback_message(update, context)
                return

            if product.get("requires_email"):
                context.user_data["pending_purchase"] = {
                    "token": token,
                    "quantity": quantity,
                    "slot_months": None,
                }

                await query.edit_message_text(
                    "📧 <b>NHẬP EMAIL NHẬN SẢN PHẨM</b>\n\n"
                    "Gửi email nhận sản phẩm trong một tin nhắn.\n"
                    "Ví dụ: <code>name@gmail.com</code>\n\n"
                    "Gửi /cancel để hủy.",
                    parse_mode=ParseMode.HTML,
                )
                await track_callback_message(update, context)
                return

            await _show_confirm(
                update,
                context,
                product=product,
                quantity=quantity,
                customer_email=None,
                slot_months=None,
            )
            return

        if data.startswith("month:"):
            _, token, quantity_text, month_text = data.split(":", 3)

            context.user_data["pending_purchase"] = {
                "token": token,
                "quantity": max(1, int(quantity_text)),
                "slot_months": int(month_text),
            }

            await query.edit_message_text(
                "📧 <b>NHẬP EMAIL NHẬN SẢN PHẨM</b>\n\n"
                "Gửi email nhận sản phẩm trong một tin nhắn.\n"
                "Ví dụ: <code>name@gmail.com</code>\n\n"
                "Gửi /cancel để hủy.",
                parse_mode=ParseMode.HTML,
            )
            await track_callback_message(update, context)
            return

        if data.startswith("confirm:"):
            _, token, quantity_text, month_text = data.split(":", 3)
            product = await catalog_service.get_product(token)
            user = update.effective_user

            if not product or not user:
                await query.edit_message_text(
                    "Phiên mua hàng không còn hợp lệ. Vui lòng mở lại sản phẩm."
                )
                return

            pending = context.user_data.get("confirmed_purchase", {})
            customer_email = pending.get("customer_email")
            slot_months = int(month_text) if int(month_text) > 0 else None

            if product.get("requires_email") and not customer_email:
                await query.edit_message_text(
                    "Sản phẩm này cần email nhận hàng. Vui lòng mở lại sản phẩm và bấm Mua ngay."
                )
                return

            if product.get("requires_slot_months") and not slot_months:
                await query.edit_message_text(
                    "Sản phẩm này cần chọn thời hạn. Vui lòng mở lại sản phẩm."
                )
                return

            locks = context.application.bot_data.setdefault("purchase_locks", {})
            lock = locks.setdefault(user.id, asyncio.Lock())

            if lock.locked():
                await query.answer(
                    "Một đơn hàng khác đang được xử lý. Vui lòng chờ.",
                    show_alert=True,
                )
                return

            async with lock:
                await query.edit_message_text(
                    "⏳ Đang xử lý đơn hàng...\n"
                    "Vui lòng không bấm lại nút mua."
                )

                try:
                    result = await purchase_for_user(
                        telegram_id=user.id,
                        product=product,
                        quantity=max(1, int(quantity_text)),
                        customer_email=customer_email,
                        slot_months=slot_months,
                    )
                except OrderError as exc:
                    await query.edit_message_text(
                        "❌ <b>KHÔNG THỂ MUA HÀNG</b>\n\n" + str(exc),
                        parse_mode=ParseMode.HTML,
                    )
                    await track_callback_message(update, context)
                    return

                context.user_data.pop("confirmed_purchase", None)
                context.user_data.pop("pending_purchase", None)

                await query.edit_message_text(
                    str(result["delivery_text"]),
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )

                # Bảo vệ thông tin tài khoản/mật khẩu khỏi cleanup tự động.
                if query.message:
                    forget_message(context, query.message.message_id)
            return

        if data.startswith("order:"):
            _, order_id_text = data.split(":", 1)
            await show_order_detail(update, context, int(order_id_text))
            return

        await query.answer("Chức năng này hiện chưa được hỗ trợ.", show_alert=True)

    except Exception:
        logger.exception("Callback error")
        try:
            await query.edit_message_text(
                "❌ Có lỗi xảy ra. Vui lòng quay lại trang chủ và thử lại."
            )
            await track_callback_message(update, context)
        except Exception:
            pass


async def _show_confirm(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    product: dict,
    quantity: int,
    customer_email: str | None,
    slot_months: int | None,
) -> None:
    user = update.effective_user
    if not user:
        return

    db_user = get_user(user.id)
    lang = get_user_language(user.id)

    if not db_user:
        await update.callback_query.edit_message_text(
            "Vui lòng gửi /start trước khi mua hàng."
        )
        return

    context.user_data["confirmed_purchase"] = {
        "customer_email": customer_email,
    }

    await update.callback_query.edit_message_text(
        confirm_order_text(
            user=db_user,
            product=product,
            quantity=quantity,
            customer_email=customer_email,
            slot_months=slot_months,
            lang=lang,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=confirm_order_keyboard(
            token=product["token"],
            quantity=quantity,
            slot_months=slot_months,
            lang=lang,
        ),
    )
    await track_callback_message(update, context)


async def handle_pending_email(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    pending = context.user_data.get("pending_purchase")

    if not pending:
        return False

    message = update.effective_message
    email = (message.text or "").strip()

    if not valid_email(email):
        await delete_trigger_message(update, context)
        await send_temporary_notice(
            update,
            context,
            "Email chưa đúng định dạng. Ví dụ: name@gmail.com",
        )
        return True

    product = await catalog_service.get_product(pending["token"])

    if not product:
        context.user_data.pop("pending_purchase", None)
        await begin_screen(update, context)
        await send_screen_text(update, context, "Sản phẩm không còn tồn tại.")
        return True

    user = update.effective_user
    db_user = get_user(user.id) if user else None
    lang = get_user_language(user.id) if user else "vi"

    if not db_user:
        await begin_screen(update, context)
        await send_screen_text(update, context, "Vui lòng gửi /start trước khi mua hàng.")
        return True

    context.user_data.pop("pending_purchase", None)
    context.user_data["confirmed_purchase"] = {"customer_email": email}

    # Xóa tin nhắn chứa email và màn hình nhập cũ để bảo vệ riêng tư.
    await begin_screen(update, context)
    await send_screen_text(
        update,
        context,
        confirm_order_text(
            user=db_user,
            product=product,
            quantity=int(pending["quantity"]),
            customer_email=email,
            slot_months=pending.get("slot_months"),
            lang=lang,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=confirm_order_keyboard(
            token=product["token"],
            quantity=int(pending["quantity"]),
            slot_months=pending.get("slot_months"),
            lang=lang,
        ),
    )

    return True
