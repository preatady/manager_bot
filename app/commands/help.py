from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.config import settings
from app.database import get_user_language
from app.keyboards import main_keyboard
from app.services.message_service import begin_screen, send_screen_text
from app.services.content_service import render_content


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await begin_screen(update, context)
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"
    text = render_content("help", lang)
    await send_screen_text(update, context, text, parse_mode=ParseMode.HTML, reply_markup=main_keyboard(lang))


async def support_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await begin_screen(update, context)
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"
    username = settings.support_username.lstrip("@") if settings.support_username else ""
    support_value = f"@{username}" if username else "-"
    text = render_content("support", lang, support_username=support_value)
    await send_screen_text(update, context, text, parse_mode=ParseMode.HTML, reply_markup=main_keyboard(lang))


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    await begin_screen(update, context)
    lang = get_user_language(user.id)
    await send_screen_text(update, context, render_content("id", lang, telegram_id=user.id), parse_mode=ParseMode.HTML)
