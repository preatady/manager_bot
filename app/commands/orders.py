from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.database import get_order, get_user_language, list_user_orders
from app.keyboards import orders_keyboard
from app.services.message_service import (
    begin_screen,
    forget_message,
    safe_callback_answer,
    safe_edit_screen,
    send_screen_text,
    track_callback_message,
)
from app.views import order_detail_text, orders_text


async def send_orders(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    edit: bool = False,
) -> None:
    user = update.effective_user
    if not user:
        return

    lang = get_user_language(user.id)
    orders = list_user_orders(user.id, limit=12)
    text = orders_text(len(orders), lang)
    keyboard = orders_keyboard(orders, lang)

    if edit and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return

    await begin_screen(update, context)
    await send_screen_text(
        update,
        context,
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def orders_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await send_orders(update, context)


async def show_order_detail(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
) -> None:
    user = update.effective_user
    order = get_order(order_id)
    lang = get_user_language(user.id) if user else "vi"

    if not user or not order or int(order["telegram_id"]) != user.id:
        await safe_callback_answer(
            update,
            "Bạn không có quyền xem đơn này.",
            show_alert=True,
        )
        return

    detail_message = await safe_edit_screen(
        update,
        context,
        order_detail_text(order, lang),
        parse_mode=ParseMode.HTML,
        reply_markup=orders_keyboard([], lang),
        disable_web_page_preview=True,
    )

    # Đơn đã giao có thể chứa tài khoản/mật khẩu, không tự xóa ở lần điều hướng sau.
    if order.get("delivery_text") and detail_message:
        forget_message(context, detail_message.message_id)
    else:
        await track_callback_message(update, context)
