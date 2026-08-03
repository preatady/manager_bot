from __future__ import annotations

import asyncio
import logging

from telegram import BotCommand, Update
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
from app.database import initialize_database, list_provider_pending_orders
from app.handlers.callbacks import callback_router
from app.services.order_service import reconcile_datammo_order
from app.handlers.messages import text_router


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)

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


class SmartOpsLoggingBot(ExtBot):
    """ExtBot ghi lại nội dung bot gửi/sửa mà không đổi logic handler hiện tại."""

    async def send_message(self, chat_id, text, *args, **kwargs):
        result = await super().send_message(chat_id, text, *args, **kwargs)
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
        result = await super().edit_message_text(text, *args, **kwargs)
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

    # Tự đồng bộ icon từ brands_jaba khi bot khởi động. Chỉ điền hãng
    # còn thiếu để không ghi đè cấu hình đã có nếu pack thay đổi thứ tự.
    try:
        result = await auto_setup_brands_jaba(application, force=False)
        logger.info(
            "Auto icon brands_jaba: mapped=%s, existing=%s, unresolved=%s",
            len(result["mapped"]),
            len(result["skipped_existing"]),
            len(result["unresolved"]),
        )
    except Exception:
        logger.exception("Không thể tự đồng bộ icon brands_jaba lúc khởi động")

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
