from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.database import set_user_language, upsert_user
from app.i18n import LANGUAGES, t
from app.keyboards import home_inline_keyboard, hot_products_keyboard, main_keyboard
from app.services.catalog_service import catalog_service
from app.services.message_service import (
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

async def send_home(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    edit: bool = False,
    replace_existing: bool = True,
) -> None:
    """Hiển thị trang chủ.

    Khi được gọi từ callback, bot sửa đúng tin nhắn hiện tại.
    Khi được gọi bằng /start, replace_existing=False để tuyệt đối không xóa
    bất kỳ tin nhắn nào trước khi nội dung mới xuất hiện.
    """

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


async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Trang chủ mở an toàn, lần đầu sẽ hỏi ngôn ngữ."""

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
        await prompt_language(update, context)
        return

    await send_home(
        update,
        context,
        replace_existing=False,
    )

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


async def set_language_and_open_home(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    language_code: str,
) -> None:
    user = update.effective_user
    query = update.callback_query
    if not user or not query:
        return

    set_user_language(user.id, language_code)
    await safe_edit_screen(
        update,
        context,
        t("language_saved", language_code),
        parse_mode=ParseMode.HTML,
    )
    await send_home(update, context, replace_existing=False)

    try:
        hot_products = await catalog_service.hot_products()
        await send_screen_text(
            update,
            context,
            hot_header_text(len(hot_products), language_code, hot_products),
            replace_existing=False,
            parse_mode=ParseMode.HTML,
            reply_markup=hot_products_keyboard(hot_products, language_code),
        )
    except Exception:
        pass
