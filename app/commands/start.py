from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.database import set_user_language, upsert_user
from app.i18n import LANGUAGES, t
from app.keyboards import home_inline_keyboard, hot_products_keyboard, main_keyboard
from app.services.catalog_service import catalog_service
from app.services.membership_gate import (
    check_user_membership,
    membership_check_message,
    membership_gate_config,
    membership_gate_keyboard,
    membership_gate_text,
)
from app.services.message_service import (
    safe_callback_answer,
    safe_edit_screen,
    send_home_text,
    send_screen_text,
)
from app.views import hot_header_text, user_home_text


def language_keyboard() -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton("🇻🇳 Tiếng Việt", callback_data="lang:vi"),
        InlineKeyboardButton("🇺🇸 English", callback_data="lang:en"),
        InlineKeyboardButton("🇨🇳 中文", callback_data="lang:zh"),
    ]]
    return InlineKeyboardMarkup(rows)


async def prompt_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_home_text(
        update,
        context,
        t("language_title", "vi"),
        replace_existing=False,
        parse_mode=ParseMode.HTML,
        reply_markup=language_keyboard(),
    )


async def _show_language_in_current_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await safe_edit_screen(
        update,
        context,
        t("language_title", "vi"),
        parse_mode=ParseMode.HTML,
        reply_markup=language_keyboard(),
    )


async def send_membership_gate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    language: str = "vi",
    edit: bool = False,
    replace_existing: bool = False,
) -> None:
    config = membership_gate_config()
    text = membership_gate_text(config, language)
    keyboard = membership_gate_keyboard(config, language)

    if edit and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        return

    await send_home_text(
        update,
        context,
        text,
        replace_existing=replace_existing,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def send_home(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    edit: bool = False,
    replace_existing: bool = True,
    prepare: bool = True,
) -> None:
    user = update.effective_user
    if not user:
        return

    db_user = upsert_user(
        telegram_id=user.id,
        full_name=user.full_name,
        username=user.username,
    )
    lang = str(db_user.get("preferred_language") or "vi")

    if edit and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            user_home_text(db_user, lang),
            parse_mode=ParseMode.HTML,
            reply_markup=home_inline_keyboard(lang),
            disable_web_page_preview=True,
        )
        return

    await send_home_text(
        update,
        context,
        user_home_text(db_user, lang),
        replace_existing=replace_existing,
        parse_mode=ParseMode.HTML,
        reply_markup=main_keyboard(lang),
        disable_web_page_preview=True,
    )


async def _send_hot_products_after_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    language: str,
) -> None:
    try:
        hot_products = await catalog_service.hot_products()
        await send_screen_text(
            update,
            context,
            hot_header_text(len(hot_products), language, hot_products),
            replace_existing=False,
            parse_mode=ParseMode.HTML,
            reply_markup=hot_products_keyboard(hot_products, language),
        )
    except Exception:
        await send_screen_text(
            update,
            context,
            "⚠️ Chưa tải được sản phẩm nổi bật. Bấm “Sản phẩm” để thử lại.",
            replace_existing=False,
        )


async def continue_start_after_membership(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    verified_from_callback: bool = False,
) -> None:
    user = update.effective_user
    if not user:
        return

    db_user = upsert_user(
        telegram_id=user.id,
        full_name=user.full_name,
        username=user.username,
    )
    language = str(db_user.get("preferred_language") or "").strip().lower()

    if language not in LANGUAGES:
        if verified_from_callback and update.callback_query:
            await _show_language_in_current_message(update, context)
        else:
            await prompt_language(update, context)
        return

    if verified_from_callback and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            "✅ <b>Xác minh thành công</b>\n\nBạn đã có thể sử dụng bot.",
            parse_mode=ParseMode.HTML,
        )

    await send_home(update, context, replace_existing=False)
    await _send_hot_products_after_start(update, context, language)


async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user
    if not user:
        return

    db_user = upsert_user(
        telegram_id=user.id,
        full_name=user.full_name,
        username=user.username,
    )
    language = str(db_user.get("preferred_language") or "").strip().lower()
    gate_language = language if language in LANGUAGES else "vi"

    config = membership_gate_config()
    if config.get("enabled"):
        joined, _reason = await check_user_membership(
            context.bot,
            user.id,
            config=config,
        )
        if not joined:
            await send_membership_gate(
                update,
                context,
                language=gate_language,
                replace_existing=False,
            )
            return

    await continue_start_after_membership(
        update,
        context,
        verified_from_callback=False,
    )


async def handle_membership_check(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user
    if not user:
        return

    db_user = upsert_user(
        telegram_id=user.id,
        full_name=user.full_name,
        username=user.username,
    )
    language = str(db_user.get("preferred_language") or "").strip().lower()
    gate_language = language if language in LANGUAGES else "vi"

    config = membership_gate_config()
    if not config.get("enabled"):
        await safe_callback_answer(update, "Đã xác minh.")
        await continue_start_after_membership(
            update,
            context,
            verified_from_callback=True,
        )
        return

    joined, reason = await check_user_membership(
        context.bot,
        user.id,
        config=config,
    )
    if not joined:
        await safe_callback_answer(
            update,
            membership_check_message(reason, gate_language),
            show_alert=True,
        )
        return

    await safe_callback_answer(update, "✅ Xác minh thành công")
    await continue_start_after_membership(
        update,
        context,
        verified_from_callback=True,
    )


async def set_language_and_open_home(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    language_code: str,
) -> None:
    user = update.effective_user
    query = update.callback_query
    if not user or not query:
        return

    config = membership_gate_config()
    if config.get("enabled"):
        joined, reason = await check_user_membership(
            context.bot,
            user.id,
            config=config,
        )
        if not joined:
            await safe_callback_answer(
                update,
                membership_check_message(reason, language_code),
                show_alert=reason not in {"left", "kicked", "not_member"},
            )
            await send_membership_gate(
                update,
                context,
                language=language_code,
                edit=True,
            )
            return

    set_user_language(user.id, language_code)
    await safe_edit_screen(
        update,
        context,
        t("language_saved", language_code),
        parse_mode=ParseMode.HTML,
    )
    await send_home(update, context, replace_existing=False)
    await _send_hot_products_after_start(update, context, language_code)
