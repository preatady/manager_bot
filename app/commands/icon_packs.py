from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, ContextTypes

from app.commands.admin import is_admin
from app.database import get_brand_icon_map, remove_brand_icon, set_brand_icon
from app.utils import BRAND_LABELS, BRAND_SLUG_ALIASES, canonical_brand_slug, escape_html


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PackSpec:
    name: str
    title: str
    url: str
    priority: int


@dataclass(frozen=True)
class PackEmoji:
    pack_name: str
    pack_title: str
    index: int
    custom_emoji_id: str
    alt: str = ""


# Pack công khai để bot tự rà. Khách hàng không phải cài bất kỳ pack nào.
PACKS: tuple[PackSpec, ...] = (
    PackSpec("brands_jaba", "3D Animated Apps", "https://t.me/addemoji/brands_jaba", 0),
    PackSpec("Ai_Complex", "Popular AI Services", "https://t.me/addemoji/Ai_Complex", 5),
    PackSpec("AppsIconsWB", "Apps Icon", "https://t.me/addemoji/AppsIconsWB", 10),
    PackSpec("ApplicationEmoji", "Application Emoji", "https://t.me/addemoji/ApplicationEmoji", 20),
    PackSpec("AppIcon_new", "App Icon", "https://t.me/addemoji/AppIcon_new", 30),
    PackSpec("AppLogosEmoji", "Apps / Services Logos", "https://t.me/addemoji/AppLogosEmoji", 35),
    PackSpec("soft_jaba", "File Extensions and Tech Apps", "https://t.me/addemoji/soft_jaba", 40),
    PackSpec("logos_td", "Social Media Icons", "https://t.me/addemoji/logos_td", 50),
)

PACK_URL = PACKS[0].url


# ID đã từng chạy đúng trong chính project này trước v4. Đây là bootstrap
# deterministic, KHÔNG phải suy đoán theo emoji alt. Custom emoji ID của
# Telegram là global; khách không cần add pack.
VERIFIED_CUSTOM_EMOJI_IDS: dict[str, str] = {
    "adobe": "5334908126812457190",
    "apple": "5361572653880595651",
    "canva": "5310174947753098654",
    "discord": "5334699142293768329",
    "duolingo": "5253486503341866013",
    "elevenlabs": "5251452995241001693",
    "facebook": "5314304391304468710",
    "google_drive": "5251717926003687521",
    "google_one": "5334529959237011149",
    "instagram": "5363974640110688776",
    "spotify": "5269320879531114916",
    "telegram": "5314796122110192200",
    "youtube": "5319114651596783198",
}


# Chỉ giữ index đã xác minh. Tuyệt đối không map brand theo `sticker.emoji`
# vì các pack logo thường dùng alt như 🤖/🎵 cho nhiều logo khác nhau.
PACK_POSITION_HINTS: dict[str, dict[str, tuple[int, ...]]] = {
    "brands_jaba": {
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
    },
    "ApplicationEmoji": {
        "discord": (4,),
        "facebook": (5,),
        "instagram": (10,),
        "telegram": (26,),
        "tiktok": (28,),
        "youtube": (36,),
    },
}


# Model/sub-brand dùng logo của hệ sinh thái mẹ khi canonical brand đã có
# custom emoji đáng tin cậy. Không tạo một mapping "na ná" riêng.
ICON_FAMILY_ALIASES: dict[str, str] = {
    "codex": "chatgpt",
    "openai": "chatgpt",
    "gpt": "chatgpt",
    "sora": "chatgpt",
    "sonnet": "claude",
    "opus": "claude",
    "anthropic": "claude",
    "claude_code": "claude",
    "veo": "gemini",
    "google_ai": "gemini",
    "google_ai_pro": "gemini",
    "google_ai_ultra": "gemini",
    "flow": "gemini",
    "nitro": "discord",
    "photoshop": "adobe",
    "lightroom": "adobe",
    "premiere": "adobe",
    "acrobat": "adobe",
    "creative_cloud": "adobe",
    "office": "microsoft",
    "office_365": "microsoft",
    "microsoft_365": "microsoft",
    "onedrive": "microsoft",
    "copilot": "microsoft",
    "icloud": "apple",
    "apple_music": "apple",
    "youtube_music": "youtube",
}


def _is_admin_update(update: Update) -> bool:
    user = update.effective_user
    return is_admin(user.id if user else None)


async def _load_pack(bot: Any, spec: PackSpec) -> list[PackEmoji]:
    sticker_set = await bot.get_sticker_set(spec.name)
    result: list[PackEmoji] = []
    for index, sticker in enumerate(sticker_set.stickers):
        custom_id = str(getattr(sticker, "custom_emoji_id", "") or "").strip()
        if not custom_id:
            continue
        result.append(
            PackEmoji(
                pack_name=spec.name,
                pack_title=spec.title,
                index=index,
                custom_emoji_id=custom_id,
                alt=str(getattr(sticker, "emoji", "") or ""),
            )
        )
    return result


async def _load_all_packs(bot: Any) -> tuple[dict[str, list[PackEmoji]], dict[str, str]]:
    loaded: dict[str, list[PackEmoji]] = {}
    errors: dict[str, str] = {}

    for spec in sorted(PACKS, key=lambda item: item.priority):
        try:
            items = await _load_pack(bot, spec)
            if items:
                loaded[spec.name] = items
            else:
                errors[spec.name] = "pack không có custom_emoji_id"
        except Exception as exc:
            errors[spec.name] = str(exc)
            logger.warning("Bỏ qua emoji pack %s: %s", spec.name, exc)

    # Không raise nếu Telegram tạm lỗi mạng. Các ID verified vẫn được dùng và
    # UI vẫn có Unicode fallback, nên bot khởi động bình thường.
    return loaded, errors


def _pick_by_position(slug: str, packs: dict[str, list[PackEmoji]]) -> PackEmoji | None:
    for spec in sorted(PACKS, key=lambda item: item.priority):
        hints = PACK_POSITION_HINTS.get(spec.name, {}).get(slug, ())
        if not hints:
            continue
        by_index = {item.index: item for item in packs.get(spec.name, ())}
        for index in hints:
            if index in by_index:
                return by_index[index]
    return None


def _verified_item(slug: str) -> PackEmoji | None:
    emoji_id = str(VERIFIED_CUSTOM_EMOJI_IDS.get(slug) or "").strip()
    if not emoji_id:
        return None
    return PackEmoji(
        pack_name="verified-project-map",
        pack_title="Verified project mapping",
        index=-1,
        custom_emoji_id=emoji_id,
    )


def _canonical_brand_slugs() -> list[str]:
    result: list[str] = []
    for slug in BRAND_LABELS:
        canonical = canonical_brand_slug(slug)
        if canonical != "other" and canonical not in result:
            result.append(canonical)
    return result


async def auto_setup_brand_icons(
    application: Application,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Đồng bộ brand icon an toàn, tự chạy, không yêu cầu khách setup.

    v5 sửa lỗi nhận diện của v4:
    - bỏ hoàn toàn auto-map bằng alt emoji mơ hồ;
    - ưu tiên ID đã chạy đúng trong project + index pack đã xác minh;
    - tự xóa mapping v4 sai nếu ID đó đến từ pack auto đang tải;
    - giữ mapping admin set tay từ nguồn ngoài khi không dùng `force`;
    - brand chưa xác minh dùng Unicode đúng brand thay vì logo custom sai.
    """

    packs, pack_errors = await _load_all_packs(application.bot)
    current = get_brand_icon_map()
    all_auto_pack_ids = {
        item.custom_emoji_id
        for items in packs.values()
        for item in items
    }

    mapped: dict[str, PackEmoji] = {}
    upgraded: dict[str, PackEmoji] = {}
    removed_stale: list[str] = []
    skipped_existing: list[str] = []
    unresolved: list[str] = []

    for slug in _canonical_brand_slugs():
        existing_id = str(current.get(slug) or "").strip()
        verified = _verified_item(slug)
        positioned = _pick_by_position(slug, packs)
        candidate = verified or positioned

        if candidate is not None:
            if existing_id == candidate.custom_emoji_id:
                skipped_existing.append(slug)
                continue

            # Mapping ngoài các pack auto được xem là admin set tay. Preserve ở
            # startup; /autoicons (force=True) mới ép thay.
            manual_external = bool(existing_id) and existing_id not in all_auto_pack_ids
            if manual_external and not force:
                skipped_existing.append(slug)
                continue

            set_brand_icon(slug, candidate.custom_emoji_id)
            if existing_id:
                upgraded[slug] = candidate
            else:
                mapped[slug] = candidate
            continue

        if existing_id:
            # Đây là bước self-heal quan trọng: v4 có thể đã chọn nhầm một icon
            # chỉ vì alt giống nhau. Nếu ID đang nằm trong pack auto mà hiện tại
            # không có mapping verified/index cho brand này thì xóa nó.
            if existing_id in all_auto_pack_ids:
                remove_brand_icon(slug)
                removed_stale.append(slug)
                unresolved.append(slug)
            else:
                skipped_existing.append(slug)
        else:
            unresolved.append(slug)

    final_map = get_brand_icon_map()
    inherited: dict[str, str] = {}
    removed_aliases: list[str] = []
    aliases = {**BRAND_SLUG_ALIASES, **ICON_FAMILY_ALIASES}

    for alias, canonical in aliases.items():
        canonical = canonical_brand_slug(canonical)
        emoji_id = str(final_map.get(canonical) or "").strip()
        existing_alias = str(final_map.get(alias) or "").strip()
        if emoji_id:
            if existing_alias != emoji_id:
                set_brand_icon(alias, emoji_id)
            inherited[alias] = canonical
        elif existing_alias and existing_alias in all_auto_pack_ids:
            remove_brand_icon(alias)
            removed_aliases.append(alias)

    result = {
        "mapped": mapped,
        "upgraded": upgraded,
        "removed_stale": removed_stale,
        "removed_aliases": removed_aliases,
        "skipped_existing": skipped_existing,
        "unresolved": unresolved,
        "inherited": inherited,
        "loaded_packs": {name: len(items) for name, items in packs.items()},
        "pack_errors": pack_errors,
        "mapping_version": 5,
    }
    application.bot_data["brand_icons_auto_setup"] = result
    application.bot_data["brands_jaba_auto_setup"] = result
    return result


async def auto_setup_brands_jaba(
    application: Application,
    *,
    force: bool = False,
) -> dict[str, Any]:
    return await auto_setup_brand_icons(application, force=force)


def _mapping_source(item: PackEmoji) -> str:
    if item.index < 0:
        return "verified"
    return f"{item.pack_name} #{item.index + 1}"


def _result_text(result: dict[str, Any]) -> str:
    mapped: dict[str, PackEmoji] = result["mapped"]
    upgraded: dict[str, PackEmoji] = result.get("upgraded") or {}
    removed_stale: list[str] = result.get("removed_stale") or []
    unresolved: list[str] = result["unresolved"]
    loaded = result.get("loaded_packs") or {}

    lines = [
        "✅ <b>APP ICON AUTO-MAPPING V5 HOÀN TẤT</b>",
        "",
        f"Đã tải: <b>{len(loaded)}</b> emoji pack",
        f"Gắn mới: <b>{len(mapped)}</b> brand",
        f"Sửa mapping: <b>{len(upgraded)}</b> brand",
        f"Xóa mapping nghi sai v4: <b>{len(removed_stale)}</b> brand",
    ]

    if loaded:
        lines.extend(["", "<b>Pack đang dùng:</b>"])
        for name, count in loaded.items():
            lines.append(f"• {escape_html(name)} · {count} icon")

    if mapped or upgraded:
        lines.extend(["", "<b>Mapping vừa cập nhật:</b>"])
        merged = {**mapped, **upgraded}
        for slug, item in merged.items():
            label = BRAND_LABELS.get(slug, slug)
            lines.append(f"• {escape_html(label)} ← {escape_html(_mapping_source(item))}")

    if removed_stale:
        lines.extend(["", "<b>Đã loại icon không chắc chắn:</b>"])
        for slug in removed_stale:
            lines.append(f"• {escape_html(BRAND_LABELS.get(slug, slug))}")

    inherited = result.get("inherited") or {}
    if inherited:
        lines.extend(["", f"Merge hệ sinh thái: <b>{len(inherited)}</b> alias"])

    if unresolved:
        lines.extend(
            [
                "",
                f"Fallback Unicode an toàn: <b>{len(unresolved)}</b> brand",
                "Không còn đoán logo custom khi Telegram pack không có metadata tên brand.",
            ]
        )

    if result.get("pack_errors"):
        lines.extend(["", "<i>Pack lỗi/không tồn tại được bỏ qua; bot vẫn chạy bình thường.</i>"])

    return "\n".join(lines)


async def auto_icons_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin_update(update):
        await update.effective_message.reply_text("Bạn không có quyền dùng lệnh này.")
        return

    loading = await update.effective_message.reply_text(
        "⏳ Đang xác minh app icon và dọn mapping cũ..."
    )

    try:
        result = await auto_setup_brand_icons(context.application, force=True)
        await loading.edit_text(
            _result_text(result),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔥 Xem sản phẩm hot", callback_data="hot")],
                    [InlineKeyboardButton("Mở brands_jaba", url=PACK_URL)],
                ]
            ),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Không thể auto setup app icons")
        await loading.edit_text(
            "❌ Không thể tự đồng bộ app icon.\n\n"
            f"<code>{escape_html(exc)}</code>",
            parse_mode=ParseMode.HTML,
        )


async def icon_packs_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await auto_icons_command(update, context)


async def handle_icon_pack_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return

    if not _is_admin_update(update):
        await query.answer("Bạn không có quyền.", show_alert=True)
        return

    await query.answer()
    await query.edit_message_text(
        "Icon app được tự đồng bộ bằng mapping đã xác minh.\n\n"
        "Khách không cần cài emoji pack. Brand chưa xác minh tự dùng emoji Unicode đúng hãng, không gắn nhầm logo.",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Mở brands_jaba", url=PACK_URL)]]
        ),
    )
