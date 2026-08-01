from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, ContextTypes

from app.commands.admin import is_admin
from app.database import get_brand_icon_map, set_brand_icon
from app.utils import BRAND_LABELS, escape_html


logger = logging.getLogger(__name__)

PACK_NAME = "brands_jaba"
PACK_TITLE = "Brands Jaba"
PACK_URL = "https://t.me/addemoji/brands_jaba"


# Telegram trả về emoji gốc (alt) của từng custom emoji. Bot dùng các hint
# này để tự nhận diện logo mà không cần admin bấm từng icon rồi chọn hãng.
BRAND_ALT_HINTS: dict[str, tuple[str, ...]] = {
    "codex": ("🧩", "💻", "⌨️", "🤖"),
    "chatgpt": ("🤖", "🧠", "💬", "⚫"),
    "claude": ("🟠", "🧠", "💬", "☀️"),
    "gemini": ("✨", "💎", "♊", "⭐"),
    "veo": ("🎬", "🎞️", "📹", "▶️"),
    "google_one": ("🔷", "1️⃣", "☁️", "🟦"),
    "google_drive": ("📁", "☁️", "🔺", "🗂️"),
    "youtube": ("▶️", "📺", "🔴", "🎥"),
    "netflix": ("🎬", "🍿", "🔴", "📺"),
    "canva": ("🖼️", "🎨", "🟣", "📝"),
    "adobe": ("🎨", "🅰️", "🖌️", "🟥"),
    "cursor": ("🖥️", "⌨️", "💻", "🖱️"),
    "deepseek": ("🐋", "🔎", "🌀", "🌊"),
    "duolingo": ("🦉", "🟢", "📚", "🗣️"),
    "spotify": ("🎧", "🎵", "🟢", "🎶"),
    "capcut": ("✂️", "🎬", "🎞️", "⚫"),
    "midjourney": ("⛵", "🎨", "🖼️", "🌊"),
    "perplexity": ("🔎", "❓", "🧠", "🔍"),
    "notion": ("📝", "📓", "⬛", "📄"),
    "figma": ("🎛️", "🎨", "🟣", "🧩"),
    "elevenlabs": ("🔊", "🎙️", "🗣️", "🎧"),
    "microsoft": ("🪟", "💻", "🟦", "🏢"),
    "telegram": ("✈️", "📨", "💬", "🔵"),
    "discord": ("🎮", "💬", "🟣", "👾"),
    "zoom": ("📹", "🎥", "🔵", "💻"),
    "tiktok": ("🎵", "🎬", "⚫", "🎶"),
    "instagram": ("📸", "📷", "🟣", "🌈"),
    "facebook": ("📘", "🔵", "👥", "💬"),
    "apple": ("🍎", "🎵", "⚪", "📱"),
}


# Hint vị trí cho các logo nhìn thấy rõ trong phiên bản hiện tại của pack.
# Chỉ được dùng khi alt không đủ rõ. Index là 0-based.
BRANDS_JABA_POSITION_HINTS: dict[str, tuple[int, ...]] = {
    "spotify": (1,),
    "youtube": (2, 46),
    "apple": (3,),
    "google_drive": (12,),
    "telegram": (21,),
    "facebook": (22,),
    "discord": (24,),
    "instagram": (34,),
    "google_one": (37,),
    "adobe": (45,),
    "canva": (51,),
}


@dataclass(frozen=True)
class PackEmoji:
    index: int
    custom_emoji_id: str
    alt: str


def _normalize_alt(value: str) -> str:
    # Bỏ variation selector và khoảng trắng để so sánh ổn định hơn.
    return re.sub(r"\s+", "", str(value or "").replace("\ufe0f", ""))


def _is_admin_update(update: Update) -> bool:
    user = update.effective_user
    return is_admin(user.id if user else None)


async def _load_brands_jaba(bot: Any) -> list[PackEmoji]:
    sticker_set = await bot.get_sticker_set(PACK_NAME)
    result: list[PackEmoji] = []

    for index, sticker in enumerate(sticker_set.stickers):
        custom_id = str(getattr(sticker, "custom_emoji_id", "") or "").strip()
        if not custom_id:
            continue

        result.append(
            PackEmoji(
                index=index,
                custom_emoji_id=custom_id,
                alt=str(getattr(sticker, "emoji", "") or ""),
            )
        )

    if not result:
        raise RuntimeError("brands_jaba không trả về custom emoji qua Bot API.")

    return result


def _pick_by_alt(
    *,
    brand_slug: str,
    pack: list[PackEmoji],
    used_ids: set[str],
) -> PackEmoji | None:
    hints = {
        _normalize_alt(value)
        for value in BRAND_ALT_HINTS.get(brand_slug, ())
        if value
    }

    if not hints:
        return None

    candidates = [
        item
        for item in pack
        if item.custom_emoji_id not in used_ids
        and _normalize_alt(item.alt) in hints
    ]

    # Chỉ tự chọn khi duy nhất để tránh gắn nhầm hai app dùng cùng emoji gốc.
    if len(candidates) == 1:
        return candidates[0]

    return None


def _pick_by_position(
    *,
    brand_slug: str,
    pack: list[PackEmoji],
    used_ids: set[str],
) -> PackEmoji | None:
    by_index = {item.index: item for item in pack}

    for index in BRANDS_JABA_POSITION_HINTS.get(brand_slug, ()):
        item = by_index.get(index)
        if item and item.custom_emoji_id not in used_ids:
            return item

    return None


async def auto_setup_brands_jaba(
    application: Application,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Tự lấy icon từ brands_jaba và lưu vào database.

    - Không dùng AppsIconsWB.
    - Khi khởi động chỉ điền hãng còn thiếu.
    - /autoicons dùng force=True để đồng bộ lại những hãng nhận diện được.
    """

    pack = await _load_brands_jaba(application.bot)
    current = get_brand_icon_map()
    used_ids: set[str] = set(current.values()) if not force else set()

    mapped: dict[str, PackEmoji] = {}
    skipped_existing: list[str] = []
    unresolved: list[str] = []

    brand_slugs = [slug for slug in BRAND_LABELS if slug != "other"]

    # Vòng 1: dùng alt chính xác, độ tin cậy cao.
    for slug in brand_slugs:
        if not force and slug in current:
            skipped_existing.append(slug)
            continue

        item = _pick_by_alt(
            brand_slug=slug,
            pack=pack,
            used_ids=used_ids,
        )
        if item:
            mapped[slug] = item
            used_ids.add(item.custom_emoji_id)

    # Vòng 2: dùng vị trí đã biết cho các app phổ biến.
    for slug in brand_slugs:
        if slug in mapped or slug in skipped_existing:
            continue

        item = _pick_by_position(
            brand_slug=slug,
            pack=pack,
            used_ids=used_ids,
        )
        if item:
            mapped[slug] = item
            used_ids.add(item.custom_emoji_id)
        else:
            unresolved.append(slug)

    for slug, item in mapped.items():
        set_brand_icon(slug, item.custom_emoji_id)

    application.bot_data["brands_jaba_auto_setup"] = {
        "mapped": {
            slug: {
                "index": item.index,
                "custom_emoji_id": item.custom_emoji_id,
                "alt": item.alt,
            }
            for slug, item in mapped.items()
        },
        "unresolved": unresolved,
        "pack_size": len(pack),
    }

    return {
        "mapped": mapped,
        "skipped_existing": skipped_existing,
        "unresolved": unresolved,
        "pack_size": len(pack),
    }


def _result_text(result: dict[str, Any]) -> str:
    mapped: dict[str, PackEmoji] = result["mapped"]
    unresolved: list[str] = result["unresolved"]
    skipped_existing: list[str] = result["skipped_existing"]

    lines = [
        "✅ <b>ĐÃ TỰ ĐỘNG SET ICON</b>",
        "",
        f"Bộ dùng: <b>{PACK_TITLE}</b>",
        f"Tổng icon trong bộ: <b>{result['pack_size']}</b>",
        f"Vừa gắn: <b>{len(mapped)}</b> hãng",
    ]

    if skipped_existing:
        lines.append(f"Giữ icon cũ: <b>{len(skipped_existing)}</b> hãng")

    if mapped:
        lines.extend(["", "<b>Đã gắn:</b>"])
        for slug, item in mapped.items():
            label = BRAND_LABELS.get(slug, slug)
            lines.append(
                f"• {escape_html(label)} · vị trí #{item.index + 1}"
            )

    if unresolved:
        lines.extend(
            [
                "",
                "<b>Chưa nhận diện chắc chắn:</b>",
                ", ".join(
                    escape_html(BRAND_LABELS.get(slug, slug))
                    for slug in unresolved
                ),
                "",
                "Các hãng này vẫn dùng emoji thường để tránh gắn nhầm logo.",
            ]
        )

    return "\n".join(lines)


async def auto_icons_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not _is_admin_update(update):
        await update.effective_message.reply_text("Bạn không có quyền dùng lệnh này.")
        return

    loading = await update.effective_message.reply_text(
        "⏳ Đang tải brands_jaba và tự nhận diện app icon..."
    )

    try:
        result = await auto_setup_brands_jaba(
            context.application,
            force=True,
        )
        await loading.edit_text(
            _result_text(result),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "🔥 Xem sản phẩm hot",
                            callback_data="hot",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "Mở bộ brands_jaba",
                            url=PACK_URL,
                        )
                    ],
                ]
            ),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Không thể auto setup brands_jaba")
        await loading.edit_text(
            "❌ Không thể tự cài icon từ brands_jaba.\n\n"
            f"<code>{escape_html(exc)}</code>",
            parse_mode=ParseMode.HTML,
        )


# Giữ alias cũ để người dùng không phải nhớ lệnh mới.
async def icon_packs_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await auto_icons_command(update, context)


async def handle_icon_pack_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    if not query:
        return

    if not _is_admin_update(update):
        await query.answer("Bạn không có quyền.", show_alert=True)
        return

    await query.answer()
    await query.edit_message_text(
        "Mục chọn icon thủ công đã được thay bằng tự động.\n\n"
        "Gửi /autoicons để đồng bộ lại toàn bộ từ brands_jaba.",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Mở brands_jaba", url=PACK_URL)]]
        ),
    )
