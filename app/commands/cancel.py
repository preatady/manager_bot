from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from app.commands.start import send_home
from app.services.message_service import begin_screen, send_temporary_notice


async def cancel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    pending_purchase = context.user_data.pop("pending_purchase", None)
    confirmed_purchase = context.user_data.pop("confirmed_purchase", None)
    had_pending = bool(pending_purchase or confirmed_purchase)

    await begin_screen(update, context)

    if had_pending:
        await send_temporary_notice(
            update,
            context,
            "✅ Đã hủy thao tác mua hàng.",
            seconds=3.0,
        )

    await send_home(update, context, prepare=False)
