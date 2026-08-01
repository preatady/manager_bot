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
from app.services.message_service import delete_trigger_message, send_temporary_notice


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await handle_pending_email(update, context):
        return

    text = update.effective_message.text.strip() if update.effective_message and update.effective_message.text else ""
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"

    if text in menu_values("quick_buy"):
        await send_hot_products(update, context); return
    if text in menu_values("products"):
        await send_categories(update, context); return
    if text in menu_values("topup"):
        context.args = []
        await topup_command(update, context); return
    if text in menu_values("orders"):
        await send_orders(update, context); return
    if text in menu_values("help"):
        await help_command(update, context); return
    if text in menu_values("support"):
        await support_command(update, context); return

    await delete_trigger_message(update, context)
    await send_temporary_notice(update, context, t("unknown", lang), reply_markup=main_keyboard(lang))
