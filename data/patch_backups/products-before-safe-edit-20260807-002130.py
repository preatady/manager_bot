from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.database import get_user_language
from app.keyboards import (
    categories_keyboard,
    hot_products_keyboard,
    product_detail_keyboard,
    product_list_keyboard,
)
from app.services.catalog_service import catalog_service
from app.services.message_service import (
    begin_screen,
    send_screen_text,
    track_callback_message,
)
from app.views import (
    categories_text,
    hot_header_text,
    product_detail_text,
    product_list_text,
)



def _lang(update: Update) -> str:
    user = update.effective_user
    return get_user_language(user.id) if user else "vi"


async def send_hot_products(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    edit: bool = False,
    prepare: bool = True,
) -> None:
    lang = _lang(update)
    products = await catalog_service.hot_products()
    text = hot_header_text(len(products), lang)
    keyboard = hot_products_keyboard(products, lang)

    if edit and update.callback_query:
        await update.callback_query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        await track_callback_message(update, context)
        return

    if prepare:
        await begin_screen(update, context)

    await send_screen_text(
        update,
        context,
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def send_categories(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    edit: bool = False,
    prepare: bool = True,
) -> None:
    lang = _lang(update)
    categories = await catalog_service.categories()
    keyboard = categories_keyboard(categories, lang)

    if edit and update.callback_query:
        await update.callback_query.edit_message_text(
            categories_text(lang, len(categories)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        await track_callback_message(update, context)
        return

    if prepare:
        await begin_screen(update, context)

    await send_screen_text(
        update,
        context,
        categories_text(lang, len(categories)),
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def products_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await send_categories(update, context)


async def hot_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await send_hot_products(update, context)


async def show_category(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    category: str,
    page: int,
) -> None:
    lang = _lang(update)
    products = await catalog_service.by_category(category)
    categories = await catalog_service.categories()
    page_size = catalog_service.category_page_size(category)

    category_item = next(
        (item for item in categories if item["slug"] == category),
        {"name": "Tất cả sản phẩm"},
    )

    await update.callback_query.edit_message_text(
        product_list_text(
            str(category_item["name"]),
            len(products),
            lang,
            products=products,
            page=page,
            page_size=page_size,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=product_list_keyboard(
            products,
            category=category,
            page=page,
            page_size=page_size,
            lang=lang,
        ),
    )
    await track_callback_message(update, context)


async def show_product_detail(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    token: str,
    quantity: int = 1,
) -> None:
    lang = _lang(update)
    product = await catalog_service.get_product(token)

    if not product:
        await update.callback_query.answer(
            "Không tìm thấy sản phẩm.",
            show_alert=True,
        )
        return

    await update.callback_query.edit_message_text(
        product_detail_text(product, quantity, lang),
        parse_mode=ParseMode.HTML,
        reply_markup=product_detail_keyboard(product, quantity, lang),
        disable_web_page_preview=True,
    )
    await track_callback_message(update, context)
