from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from app.commands.help import help_command, support_command
from app.commands.orders import send_orders
from app.commands.products import send_categories, send_hot_products
from app.commands.topup import topup_command
from app.database import get_user_language
from app.handlers.callbacks import handle_pending_email
from app.i18n import menu_values, t
from app.keyboards import main_keyboard
from app.services.message_service import (
    acquire_message_action_slot,
    delete_trigger_message,
    send_temporary_notice,
)


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await handle_pending_email(update, context):
        return

    text = update.effective_message.text.strip() if update.effective_message and update.effective_message.text else ""
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"

    action: str | None = None
    handler = None

    if text in menu_values("quick_buy"):
        action, handler = "quick_buy", send_hot_products
    elif text in menu_values("products"):
        action, handler = "products", send_categories
    elif text in menu_values("orders"):
        action, handler = "orders", send_orders
    elif text in menu_values("help"):
        action, handler = "help", help_command
    elif text in menu_values("support"):
        action, handler = "support", support_command

    if action and handler:
        slot = await acquire_message_action_slot(update, context, action)
        if slot is None:
            return
        try:
            await handler(update, context)
        finally:
            slot.release()
        return

    if text in menu_values("topup"):
        slot = await acquire_message_action_slot(update, context, "topup")
        if slot is None:
            return
        try:
            context.args = []
            await topup_command(update, context)
        finally:
            slot.release()
        return

    await delete_trigger_message(update, context)
    await send_temporary_notice(update, context, t("unknown", lang), reply_markup=main_keyboard(lang))
