from __future__ import annotations

import logging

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
    safe_callback_answer,
    safe_edit_screen,
    send_screen_text,
)
from app.views import (
    categories_text,
    hot_header_text,
    product_detail_text,
    product_list_text,
)


logger = logging.getLogger(__name__)


# 4 sản phẩm/trang giữ trọn danh sách + keyboard trong một màn hình mobile.
# Hot và danh mục dùng cùng một nhịp thị giác để người dùng không phải học lại UI.
HOT_PAGE_SIZE = 4
PAGE_SIZE = 4


def _lang(update: Update) -> str:
    user = update.effective_user
    return get_user_language(user.id) if user else "vi"


async def send_hot_products(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    page: int = 0,
    edit: bool = False,
    prepare: bool = True,
) -> None:
    lang = _lang(update)
    products = await catalog_service.hot_products()
    text = hot_header_text(
        len(products),
        lang,
        products,
        page=page,
        page_size=HOT_PAGE_SIZE,
    )
    try:
        keyboard = hot_products_keyboard(
            products,
            lang,
            page=page,
            page_size=HOT_PAGE_SIZE,
        )
    except TypeError as exc:
        # Tự cứu khi người dùng chỉ ghi đè products.py nhưng còn keyboards.py
        # phiên bản cũ. UI vẫn hoạt động thay vì crash; patch đồng bộ đi kèm
        # sẽ khôi phục pagination sạch ở lần restart hiện tại.
        if "unexpected keyword argument" not in str(exc) or "page" not in str(exc):
            raise
        logger.warning("Phát hiện app/keyboards.py cũ; dùng hot keyboard tương thích tạm thời.")
        keyboard = hot_products_keyboard(products, lang)

    if edit and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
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
    product_count = next(
        (int(item.get("count") or 0) for item in categories if item.get("slug") == "all"),
        0,
    )
    category_count = len([item for item in categories if item.get("slug") != "all"])
    text = categories_text(lang, category_count, product_count)

    if edit and update.callback_query:
        await safe_edit_screen(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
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

    category_item = next(
        (item for item in categories if item["slug"] == category),
        {"name": "Tất cả sản phẩm"},
    )

    await safe_edit_screen(
        update,
        context,
        product_list_text(
            str(category_item["name"]),
            len(products),
            lang,
            products=products,
            page=page,
            page_size=PAGE_SIZE,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=product_list_keyboard(
            products,
            category=category,
            page=page,
            page_size=PAGE_SIZE,
            lang=lang,
        ),
    )


async def show_product_detail(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    token: str,
    quantity: int = 1,
) -> None:
    lang = _lang(update)
    product = await catalog_service.get_product(token)

    if not product:
        await safe_callback_answer(update, "Không tìm thấy sản phẩm.", show_alert=True)
        return

    await safe_edit_screen(
        update,
        context,
        product_detail_text(product, quantity, lang),
        parse_mode=ParseMode.HTML,
        reply_markup=product_detail_keyboard(product, quantity, lang),
        disable_web_page_preview=True,
    )
