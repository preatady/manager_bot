from __future__ import annotations

import inspect

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup

from app.config import settings
from app.database import get_brand_icon_map
from app.emoji_runtime import custom_emoji_allowed
from app.i18n import normalize_language, t
from app.utils import brand_fallback_icon, canonical_brand_slug, compact_product_name, format_vnd, shorten


def _button(text: str, *, callback_data: str, style: str | None = None) -> InlineKeyboardButton:
    kwargs = {"text": text, "callback_data": callback_data}
    try:
        if style and "style" in inspect.signature(InlineKeyboardButton).parameters:
            kwargs["style"] = style
    except Exception:
        pass
    return InlineKeyboardButton(**kwargs)


def main_keyboard(lang: str = "vi") -> ReplyKeyboardMarkup:
    lang = normalize_language(lang)
    return ReplyKeyboardMarkup(
        [
            [t("quick_buy", lang), t("products", lang)],
            [t("topup", lang), t("orders", lang)],
            [t("help", lang), t("support", lang)],
        ],
        resize_keyboard=True,
        input_field_placeholder=t("placeholder", lang),
    )


MAIN_KEYBOARD = main_keyboard("vi")


def _custom_icon_for_slug(icon_map: dict[str, str], slug: str | None) -> str | None:
    if not slug:
        return None
    slug = canonical_brand_slug(slug)
    if not custom_emoji_allowed():
        return None
    value = str(icon_map.get(slug) or "").strip()
    return value or None


def _product_button(
    product: dict,
    *,
    callback_data: str,
    icon_map: dict[str, str],
    lang: str = "vi",
    max_total_chars: int = 38,
) -> InlineKeyboardButton:
    custom_icon_id = _custom_icon_for_slug(icon_map, str(product.get("brand_slug") or ""))
    fallback_icon = str(product.get("brand_icon") or product.get("category_icon") or "📦").strip() or "📦"
    stock = max(0, int(product.get("stock") or 0))
    stock_text = f"📦{stock}"

    # Telegram không wrap text bên trong inline button. Giữ đúng một dòng ngắn:
    # [logo] GPT PLUS TRIAL 1 THÁNG |💰89.999đ - 📦40
    # Nếu bot-owner không có Premium, SmartOpsLoggingBot sẽ tự bỏ custom icon
    # và button vẫn còn emoji Unicode fallback, khách không cần làm gì.
    fallback_prefix = "" if custom_icon_id else f"{fallback_icon} "
    suffix = f" |💰{format_vnd(product['sale_price_vnd'])} - {stock_text}"
    name_limit = max(10, int(max_total_chars) - len(suffix) - len(fallback_prefix))
    name = compact_product_name(str(product.get("name") or "Sản phẩm"), name_limit)
    text = f"{fallback_prefix}{name}{suffix}"

    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        icon_custom_emoji_id=custom_icon_id,
    )


def home_inline_keyboard(lang: str = "vi") -> InlineKeyboardMarkup:
    lang = normalize_language(lang)
    rows = [
        [InlineKeyboardButton(t("hot", lang), callback_data="hot"), InlineKeyboardButton(t("all_products", lang), callback_data="categories")],
        [InlineKeyboardButton(t("topup", lang), callback_data="topup"), InlineKeyboardButton(t("orders", lang), callback_data="orders")],
    ]
    if settings.support_link:
        rows.append([InlineKeyboardButton(t("support", lang), url=settings.support_link)])
    return InlineKeyboardMarkup(rows)


def hot_products_keyboard(
    products: list[dict],
    lang: str = "vi",
    *,
    page: int = 0,
    page_size: int = 4,
) -> InlineKeyboardMarkup:
    """Keyboard Hot tối giản: một hàng số, một hàng phân trang, một CTA chính."""
    lang = normalize_language(lang)
    page_size = max(1, int(page_size))
    total = len(products)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(int(page), total_pages - 1))
    start = page * page_size
    current = products[start:start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    if current:
        rows.append([
            InlineKeyboardButton(
                str(start + offset + 1),
                callback_data=f"pd:{product['token']}",
            )
            for offset, product in enumerate(current)
        ])

    if total_pages > 1:
        navigation: list[InlineKeyboardButton] = []
        if page > 0:
            navigation.append(InlineKeyboardButton("‹", callback_data=f"hot:{page - 1}"))
        navigation.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            navigation.append(InlineKeyboardButton("›", callback_data=f"hot:{page + 1}"))
        rows.append(navigation)

    rows.append([InlineKeyboardButton(t("view_all_brands", lang), callback_data="categories")])
    return InlineKeyboardMarkup(rows)

def categories_keyboard(categories: list[dict], lang: str = "vi") -> InlineKeyboardMarkup:
    icon_map = get_brand_icon_map()
    # Chỉ gắn custom logo cho category đại diện trực tiếp cho một brand.
    # AI Video/Creative và VPN là nhóm tổng hợp => không giả vờ dùng logo Kling
    # hay một hãng VPN cụ thể.
    category_to_brand: dict[str, str | None] = {
        "chatgpt": "chatgpt", "claude": "claude", "google": "gemini", "adobe": "adobe",
        "netflix": "netflix", "canva": "canva", "youtube": "youtube", "cursor": "cursor",
        "deepseek": "deepseek", "microsoft": "microsoft", "grok": "grok", "capcut": "capcut",
        "spotify": "spotify", "duolingo": "duolingo",
        "vpn": None, "video_ai": None, "all": None, "other": None,
    }
    buttons: list[InlineKeyboardButton] = []
    for item in categories:
        brand_slug = category_to_brand.get(item["slug"], item["slug"])
        custom_icon_id = _custom_icon_for_slug(icon_map, brand_slug) if brand_slug else None
        fallback_icon = brand_fallback_icon(brand_slug, item["icon"]) if brand_slug else item["icon"]
        fallback_prefix = "" if custom_icon_id else f"{fallback_icon} "
        buttons.append(
            InlineKeyboardButton(
                text=f"{fallback_prefix}{item['name']} ({item['count']})",
                callback_data=f"cat:{item['slug']}:0",
                icon_custom_emoji_id=custom_icon_id,
            )
        )
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(t("home", lang), callback_data="home")])
    return InlineKeyboardMarkup(rows)


def product_list_keyboard(
    products: list[dict],
    *,
    category: str,
    page: int,
    page_size: int,
    lang: str = "vi",
) -> InlineKeyboardMarkup:
    """Một hàng số thay cho nhiều nút "Xem" lặp lại, giảm chiều cao keyboard."""
    lang = normalize_language(lang)
    page_size = max(1, int(page_size))
    total = len(products)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    current = products[start:start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    if current:
        rows.append([
            InlineKeyboardButton(
                str(start + offset + 1),
                callback_data=f"pd:{product['token']}",
            )
            for offset, product in enumerate(current)
        ])

    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(InlineKeyboardButton("‹", callback_data=f"cat:{category}:{page - 1}"))
    navigation.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        navigation.append(InlineKeyboardButton("›", callback_data=f"cat:{category}:{page + 1}"))
    rows.append(navigation)
    rows.append([
        InlineKeyboardButton(t("choose_brand", lang), callback_data="categories"),
        InlineKeyboardButton(t("home", lang), callback_data="home"),
    ])
    return InlineKeyboardMarkup(rows)

def product_detail_keyboard(product: dict, quantity: int = 1, lang: str = "vi") -> InlineKeyboardMarkup:
    quantity = max(1, quantity)
    max_quantity = max(1, min(5, int(product["stock"] or 1)))
    rows: list[list[InlineKeyboardButton]] = []
    if product["type"] != "slot":
        rows.append([
            InlineKeyboardButton("➖", callback_data=f"qty:{product['token']}:{max(1, quantity - 1)}"),
            InlineKeyboardButton(str(quantity), callback_data="noop"),
            InlineKeyboardButton("➕", callback_data=f"qty:{product['token']}:{min(max_quantity, quantity + 1)}"),
        ])
    if product.get("auto_purchase_supported", True):
        # Không set success/primary => Telegram dùng style mặc định theo app/theme.
        # Label đã có icon 🛒 trong i18n; Bot API không cho ép CSS/độ trong suốt.
        rows.append([_button(t("buy_now", lang), callback_data=f"buy:{product['token']}:{quantity}")])
    else:
        rows.append([InlineKeyboardButton(t("recipient_required", lang), callback_data=f"unsupported:{product['token']}")])
    rows.append([InlineKeyboardButton(t("choose_brand", lang), callback_data=f"cat:{product['category']}:0"), InlineKeyboardButton(t("home", lang), callback_data="home")])
    return InlineKeyboardMarkup(rows)


def month_keyboard(product: dict, quantity: int, lang: str = "vi") -> InlineKeyboardMarkup:
    durations = product.get("slot_durations") or [1, 3, 6, 12]
    rows = [
        [InlineKeyboardButton(f"{month} {t('months', lang)}", callback_data=f"month:{product['token']}:{quantity}:{month}") for month in durations[index:index + 3]]
        for index in range(0, len(durations), 3)
    ]
    rows.append([_button(t("cancel", lang), callback_data=f"pd:{product['token']}", style="danger")])
    return InlineKeyboardMarkup(rows)


def confirm_order_keyboard(*, token: str, quantity: int, slot_months: int | None, lang: str = "vi") -> InlineKeyboardMarkup:
    month_value = slot_months or 0
    return InlineKeyboardMarkup([
        [_button(t("confirm_buy", lang), callback_data=f"confirm:{token}:{quantity}:{month_value}", style="success")],
        [_button(t("cancel", lang), callback_data=f"pd:{token}", style="danger")],
    ])


def orders_keyboard(orders: list[dict], lang: str = "vi") -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for order in orders:
        rows.append([InlineKeyboardButton(f"#{order['order_code']} · {shorten(order['product_name'], 25)}", callback_data=f"order:{order['id']}")])
    rows.append([InlineKeyboardButton(t("home", lang), callback_data="home")])
    return InlineKeyboardMarkup(rows)
