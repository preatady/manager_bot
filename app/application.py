from __future__ import annotations

import logging

from telegram import BotCommand
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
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
from app.database import initialize_database
from app.handlers.callbacks import callback_router
from app.handlers.messages import text_router


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)


async def post_init(application: Application) -> None:
    initialize_database()

    commands = [
        BotCommand("start", "Mở trang chủ"),
        BotCommand("hot", "Xem sản phẩm hot"),
        BotCommand("products", "Xem sản phẩm theo hãng"),
        BotCommand("nap", "Tạo QR nạp tiền VND"),
        BotCommand("orders", "Xem đơn hàng"),
        BotCommand("help", "Hướng dẫn sử dụng"),
        BotCommand("support", "Liên hệ hỗ trợ"),
        BotCommand("id", "Xem Telegram ID"),
        BotCommand("cancel", "Hủy thao tác đang nhập"),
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

    logger.info("Đã khởi tạo database và Telegram commands.")


async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    logger.exception("Bot gặp lỗi", exc_info=context.error)


def create_application() -> Application:
    application = (
        Application.builder()
        .token(settings.bot_token)
        .post_init(post_init)
        .build()
    )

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
