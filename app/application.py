from __future__ import annotations

import asyncio
import logging
import re

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ExtBot,
    MessageHandler,
    TypeHandler,
    filters,
)

from app.commands.cancel import cancel_command
from app.commands.admin import (
    approve_topup_command,
    credit_command,
    hot_add_command,
    hot_list_command,
    hot_remove_command,
    pending_command,
    source_balance_command,
    sync_command,
    set_icon_command,
    delete_icon_command,
    icons_command,
)
from app.commands.help import help_command, id_command, support_command
from app.commands.icon_packs import (
    auto_icons_command,
    auto_setup_brands_jaba,
    icon_packs_command,
)
from app.commands.orders import orders_command
from app.commands.products import hot_command, products_command
from app.commands.start import start_command
from app.commands.topup import topup_command
from app.config import settings
from app.admin.security import initialize_admin_security
from app.admin.repository import initialize_admin_database, log_chat_message
from app.database import get_brand_icon_map, initialize_database, list_provider_pending_orders
from app.emoji_runtime import custom_emoji_status, mark_custom_emoji_supported
from app.handlers.callbacks import callback_router
from app.services.order_service import reconcile_datammo_order
from app.handlers.messages import text_router
from app.utils import brand_fallback_icon


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)

# Không ghi URL Bot API ở mức INFO vì URL chứa trực tiếp bot token.
# Request lỗi vẫn được ghi ở WARNING/ERROR nhưng không spam secret vào console.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def _safe_chat_id(value: object) -> int | None:
    try:
        chat_id = int(value)
    except (TypeError, ValueError):
        return None
    return chat_id if chat_id > 0 else None


def _callback_label(data: str) -> str:
    value = str(data or "")
    exact = {
        "home": "Mở trang chủ",
        "hot": "Xem sản phẩm nổi bật",
        "categories": "Xem danh mục sản phẩm",
        "topup": "Mở nạp tiền",
        "orders": "Xem đơn hàng",
    }
    if value in exact:
        return exact[value]
    if value.startswith("lang:"):
        return {"vi": "Chọn Tiếng Việt", "en": "Chọn English", "zh": "Chọn 中文"}.get(value.split(":", 1)[1], "Đổi ngôn ngữ")
    prefixes = (
        ("cat:", "Mở danh mục sản phẩm"),
        ("pd:", "Mở chi tiết sản phẩm"),
        ("qty:", "Thay đổi số lượng"),
        ("buy:", "Bấm Mua ngay"),
        ("month:", "Chọn thời hạn"),
        ("confirm:", "Xác nhận mua hàng"),
        ("order:", "Mở chi tiết đơn hàng"),
        ("unsupported:", "Bấm sản phẩm cần xử lý thủ công"),
    )
    for prefix, label in prefixes:
        if value.startswith(prefix):
            return label
    return value or "Bấm nút trong bot"


async def capture_incoming_update(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Ghi lại tương tác riêng với bot trước khi handler chính xử lý."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or str(getattr(chat, "type", "")) != "private":
        return

    event_type = "text"
    content = ""
    metadata: dict[str, object] = {
        "update_id": update.update_id,
        "username": user.username or "",
        "full_name": user.full_name or "",
    }

    if update.callback_query:
        raw_data = str(update.callback_query.data or "")
        event_type = "callback"
        content = _callback_label(raw_data)
        metadata["callback_data"] = raw_data
        if update.callback_query.message:
            metadata["message_id"] = update.callback_query.message.message_id
    else:
        message = update.effective_message
        if not message:
            return
        metadata["message_id"] = message.message_id
        if message.text:
            content = message.text.strip()
            event_type = "command" if content.startswith("/") else "text"
        elif message.photo:
            event_type = "photo"
            content = (message.caption or "Đã gửi một ảnh").strip()
        elif message.document:
            event_type = "document"
            content = (message.caption or message.document.file_name or "Đã gửi một tệp").strip()
        elif message.contact:
            event_type = "contact"
            content = "Đã gửi thông tin liên hệ"
        else:
            event_type = "other"
            content = "Đã gửi một nội dung không phải văn bản"

    log_chat_message(
        user.id,
        direction="inbound",
        event_type=event_type,
        content=content,
        source="user",
        metadata=metadata,
    )


_CUSTOM_EMOJI_TAG_RE = re.compile(
    r'<tg-emoji\s+emoji-id=["\'][^"\']+["\']>(.*?)</tg-emoji>',
    re.IGNORECASE | re.DOTALL,
)


def _strip_custom_emoji_html(text: object) -> object:
    if not isinstance(text, str) or "<tg-emoji" not in text.lower():
        return text
    return _CUSTOM_EMOJI_TAG_RE.sub(lambda match: match.group(1), text)


def _markup_has_custom_icons(reply_markup: object) -> bool:
    if not isinstance(reply_markup, InlineKeyboardMarkup):
        return False
    return any(
        bool(getattr(button, "icon_custom_emoji_id", None))
        for row in reply_markup.inline_keyboard
        for button in row
    )


def _prefix_unicode_fallback(text: str, fallback: str, max_chars: int = 38) -> str:
    candidate = f"{fallback} {text}"
    if len(candidate) <= max_chars:
        return candidate

    # Product button có suffix giá/tồn kho quan trọng hơn phần tên. Khi retry
    # không Premium, chỉ rút gọn tên để giá và stock vẫn luôn nhìn thấy.
    marker = " |💰"
    if marker in text:
        name, tail = text.split(marker, 1)
        suffix = marker + tail
        room = max(8, max_chars - len(fallback) - 1 - len(suffix))
        compact = name if len(name) <= room else name[: max(1, room - 1)].rstrip() + "…"
        return f"{fallback} {compact}{suffix}"

    room = max(8, max_chars - len(fallback) - 1)
    compact = text if len(text) <= room else text[: max(1, room - 1)].rstrip() + "…"
    return f"{fallback} {compact}"


def _strip_custom_button_icons(reply_markup: object) -> object:
    if not isinstance(reply_markup, InlineKeyboardMarkup):
        return reply_markup

    # Một custom ID có thể được dùng cho nhiều alias. Canonical fallback icon
    # giống nhau nên reverse-map theo ID là đủ cho retry không Premium.
    reverse_map = {
        str(custom_id): str(slug)
        for slug, custom_id in get_brand_icon_map().items()
        if str(custom_id or "").strip()
    }

    rows: list[list[InlineKeyboardButton]] = []
    for row in reply_markup.inline_keyboard:
        rebuilt: list[InlineKeyboardButton] = []
        for button in row:
            custom_id = str(getattr(button, "icon_custom_emoji_id", "") or "").strip()
            text = str(button.text or "")
            if custom_id:
                slug = reverse_map.get(custom_id)
                fallback = brand_fallback_icon(slug) if slug else "📦"
                if fallback and not text.startswith(fallback):
                    text = _prefix_unicode_fallback(text, fallback)

            rebuilt.append(
                InlineKeyboardButton(
                    text=text,
                    url=getattr(button, "url", None),
                    login_url=getattr(button, "login_url", None),
                    callback_data=getattr(button, "callback_data", None),
                    switch_inline_query=getattr(button, "switch_inline_query", None),
                    switch_inline_query_current_chat=getattr(button, "switch_inline_query_current_chat", None),
                    callback_game=getattr(button, "callback_game", None),
                    web_app=getattr(button, "web_app", None),
                    pay=getattr(button, "pay", None),
                    switch_inline_query_chosen_chat=getattr(button, "switch_inline_query_chosen_chat", None),
                    copy_text=getattr(button, "copy_text", None),
                    style=getattr(button, "style", None),
                )
            )
        rows.append(rebuilt)

    return InlineKeyboardMarkup(rows)


def _contains_custom_emoji_payload(text: object, reply_markup: object) -> bool:
    return (
        isinstance(text, str)
        and "<tg-emoji" in text.lower()
    ) or _markup_has_custom_icons(reply_markup)


def _is_custom_emoji_bad_request(exc: BadRequest) -> bool:
    message = str(exc or "").upper()
    # Telegram/MTProto có thể trả tên lỗi khác nhau theo loại custom emoji.
    # BUTTON_ID_INVALID là lỗi thực tế thường gặp khi icon button không được
    # quyền sử dụng; không bắt BUTTON_DATA_INVALID để tránh che lỗi callback.
    return any(
        token in message
        for token in (
            "CUSTOM_EMOJI",
            "CUSTOM EMOJI",
            "BUTTON_ID_INVALID",
            "EMOJI_NOT_ALLOWED",
            "EMOJI INVALID",
        )
    )


def _fallback_custom_emoji_payload(text: object, kwargs: dict) -> tuple[object, dict]:
    safe_kwargs = dict(kwargs)
    safe_kwargs["reply_markup"] = _strip_custom_button_icons(safe_kwargs.get("reply_markup"))
    return _strip_custom_emoji_html(text), safe_kwargs


class SmartOpsLoggingBot(ExtBot):
    """ExtBot ghi lại nội dung bot gửi/sửa mà không đổi logic handler hiện tại."""

    async def send_message(self, chat_id, text, *args, **kwargs):
        has_custom = _contains_custom_emoji_payload(text, kwargs.get("reply_markup"))
        send_text = text
        send_kwargs = dict(kwargs)

        if custom_emoji_status() is False and has_custom:
            send_text, send_kwargs = _fallback_custom_emoji_payload(text, send_kwargs)

        try:
            result = await super().send_message(chat_id, send_text, *args, **send_kwargs)
            if has_custom and custom_emoji_status() is None:
                mark_custom_emoji_supported(True)
        except BadRequest as exc:
            if not has_custom or not _is_custom_emoji_bad_request(exc):
                raise
            # Bot API 9.4 chỉ cho icon/custom emoji nếu bot đủ quyền (ví dụ
            # owner có Premium). Retry ngay bằng Unicode để khách không thấy lỗi.
            mark_custom_emoji_supported(False)
            fallback_text, fallback_kwargs = _fallback_custom_emoji_payload(text, kwargs)
            result = await super().send_message(chat_id, fallback_text, *args, **fallback_kwargs)
            logger.warning("Custom emoji bị Telegram từ chối; đã tự chuyển UI sang Unicode fallback.")

        target = _safe_chat_id(chat_id)
        if target:
            log_chat_message(
                target,
                direction="outbound",
                event_type="text",
                content=str(text or ""),
                source="bot",
                metadata={"message_id": getattr(result, "message_id", None)},
            )
        return result

    async def edit_message_text(self, text, *args, **kwargs):
        has_custom = _contains_custom_emoji_payload(text, kwargs.get("reply_markup"))
        edit_text = text
        edit_kwargs = dict(kwargs)

        if custom_emoji_status() is False and has_custom:
            edit_text, edit_kwargs = _fallback_custom_emoji_payload(text, edit_kwargs)

        try:
            result = await super().edit_message_text(edit_text, *args, **edit_kwargs)
            if has_custom and custom_emoji_status() is None:
                mark_custom_emoji_supported(True)
        except BadRequest as exc:
            if not has_custom or not _is_custom_emoji_bad_request(exc):
                raise
            mark_custom_emoji_supported(False)
            fallback_text, fallback_kwargs = _fallback_custom_emoji_payload(text, kwargs)
            result = await super().edit_message_text(fallback_text, *args, **fallback_kwargs)
            logger.warning("Custom emoji edit bị Telegram từ chối; đã retry bằng Unicode fallback.")

        positional_chat_id = args[0] if len(args) >= 1 else None
        positional_message_id = args[1] if len(args) >= 2 else None
        target = _safe_chat_id(
            kwargs.get("chat_id")
            or positional_chat_id
            or getattr(getattr(result, "chat", None), "id", None)
        )
        if target:
            log_chat_message(
                target,
                direction="outbound",
                event_type="edited_text",
                content=str(text or ""),
                source="bot",
                metadata={
                    "message_id": kwargs.get("message_id")
                    or positional_message_id
                    or getattr(result, "message_id", None)
                },
            )
        return result

    async def send_photo(self, chat_id, photo, *args, **kwargs):
        result = await super().send_photo(chat_id, photo, *args, **kwargs)
        target = _safe_chat_id(chat_id)
        if target:
            positional_caption = args[0] if args else None
            caption = str(kwargs.get("caption") or positional_caption or "").strip()
            log_chat_message(
                target,
                direction="outbound",
                event_type="photo",
                content=caption or "Bot đã gửi một ảnh",
                source="bot",
                metadata={"message_id": getattr(result, "message_id", None)},
            )
        return result


async def datammo_order_worker(application: Application) -> None:
    """Poll các đơn DataMmo đang chờ và giao hàng khi nguồn hoàn tất."""
    while True:
        try:
            orders = list_provider_pending_orders("datammo", limit=5)
            for order in orders:
                try:
                    result = await reconcile_datammo_order(order)
                    if result.get("notify") and result.get("text"):
                        await application.bot.send_message(
                            chat_id=int(order["telegram_id"]),
                            text=str(result["text"]),
                            parse_mode="HTML",
                            disable_web_page_preview=True,
                        )
                except Exception:
                    logger.exception(
                        "Không thể đối soát đơn DataMmo id=%s",
                        order.get("id"),
                    )
                await asyncio.sleep(0.25)
            await asyncio.sleep(settings.datammo_poll_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("DataMmo order worker gặp lỗi")
            await asyncio.sleep(settings.datammo_poll_seconds)


async def post_shutdown(application: Application) -> None:
    task = application.bot_data.get("datammo_order_worker")
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def post_init(application: Application) -> None:
    initialize_database()
    initialize_admin_security()
    initialize_admin_database()

    commands = [
        BotCommand("start", "Mở trang chủ"),
        BotCommand("hot", "Xem sản phẩm nổi bật"),
        BotCommand("products", "Xem danh sách sản phẩm"),
        BotCommand("nap", "Nạp tiền bằng QR"),
        BotCommand("orders", "Xem lịch sử đơn hàng"),
        BotCommand("help", "Xem hướng dẫn sử dụng"),
        BotCommand("support", "Liên hệ hỗ trợ"),
        BotCommand("id", "Xem Telegram ID"),
        BotCommand("cancel", "Hủy thao tác hiện tại"),
    ]

    await application.bot.set_my_commands(commands)

    # Tự đồng bộ icon từ nhiều app-icon pack khi bot khởi động. Mapping lưu
    # trong SQLite; khách không cần cài pack hay chạy lệnh thiết lập.
    try:
        result = await auto_setup_brands_jaba(application, force=False)
        logger.info(
            "Auto app-icon packs: mapped=%s, existing=%s, unresolved=%s",
            len(result["mapped"]),
            len(result["skipped_existing"]),
            len(result["unresolved"]),
        )
    except Exception:
        logger.exception("Không thể tự đồng bộ app-icon packs lúc khởi động")

    if settings.datammo_configured and settings.datammo_purchase_enabled:
        application.bot_data["datammo_order_worker"] = asyncio.create_task(
            datammo_order_worker(application),
            name="datammo-order-worker",
        )
        logger.info("Đã bật DataMmo order worker.")

    logger.info("Đã khởi tạo database và Telegram commands.")


async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    logger.exception("Bot gặp lỗi", exc_info=context.error)


def create_application() -> Application:
    logging_bot = SmartOpsLoggingBot(token=settings.bot_token)
    application = (
        Application.builder()
        .bot(logging_bot)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # Chạy trước toàn bộ command/callback để lưu lịch sử tương tác.
    application.add_handler(TypeHandler(Update, capture_incoming_update, block=False), group=-100)

    # Customer commands
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(
        CommandHandler(["products", "product"], products_command)
    )
    application.add_handler(CommandHandler("hot", hot_command))
    application.add_handler(CommandHandler("orders", orders_command))
    application.add_handler(
        CommandHandler(["nap", "topup"], topup_command)
    )
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("support", support_command))
    application.add_handler(CommandHandler("id", id_command))
    application.add_handler(CommandHandler("cancel", cancel_command))

    # Admin commands
    application.add_handler(CommandHandler("credit", credit_command))
    application.add_handler(
        CommandHandler("duyetnap", approve_topup_command)
    )
    application.add_handler(
        CommandHandler("sourcebalance", source_balance_command)
    )
    application.add_handler(CommandHandler("hotadd", hot_add_command))
    application.add_handler(CommandHandler("hotremove", hot_remove_command))
    application.add_handler(CommandHandler("hotlist", hot_list_command))
    application.add_handler(CommandHandler("sync", sync_command))
    application.add_handler(CommandHandler("pending", pending_command))
    application.add_handler(CommandHandler("seticon", set_icon_command))
    application.add_handler(CommandHandler("delicon", delete_icon_command))
    application.add_handler(CommandHandler("icons", icons_command))
    application.add_handler(CommandHandler("autoicons", auto_icons_command))
    application.add_handler(
        CommandHandler(["iconpacks", "emojipacks"], icon_packs_command)
    )

    application.add_handler(CallbackQueryHandler(callback_router))

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_router,
        )
    )

    application.add_error_handler(error_handler)
    return application
