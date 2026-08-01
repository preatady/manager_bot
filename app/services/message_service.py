from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any

from telegram import Message, Update
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import ContextTypes


# Chỉ quản lý đúng 2 loại tin nhắn giao diện:
# 1) HOME: thẻ thông tin tài khoản, được giữ lại khi người dùng duyệt sản phẩm.
# 2) ACTIVE: màn hình đang thao tác như hãng, danh sách, chi tiết, đơn hàng, QR.
_HOME_MESSAGE_ID = "_home_message_id"
_ACTIVE_MESSAGE_ID = "_active_message_id"


async def _safe_delete(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    message_id: int,
) -> None:
    """Xóa một tin nhắn nếu còn tồn tại, không làm bot crash."""

    with suppress(BadRequest, Forbidden, TelegramError):
        await context.bot.delete_message(
            chat_id=chat_id,
            message_id=message_id,
        )


def _get_message_id(
    context: ContextTypes.DEFAULT_TYPE,
    key: str,
) -> int | None:
    value = context.user_data.get(key)

    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _remember_message(
    context: ContextTypes.DEFAULT_TYPE,
    key: str,
    message: Message | None,
) -> None:
    if message:
        context.user_data[key] = message.message_id


async def delete_active_screen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Chỉ xóa màn hình thao tác cũ, không xóa thẻ tài khoản hay lịch sử chat."""

    chat = update.effective_chat
    message_id = _get_message_id(context, _ACTIVE_MESSAGE_ID)

    context.user_data.pop(_ACTIVE_MESSAGE_ID, None)

    if chat and message_id:
        await _safe_delete(context, chat.id, message_id)


async def delete_home_card(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Chỉ dùng khi /start cần thay thẻ thông tin tài khoản cũ."""

    chat = update.effective_chat
    message_id = _get_message_id(context, _HOME_MESSAGE_ID)

    context.user_data.pop(_HOME_MESSAGE_ID, None)

    if chat and message_id:
        await _safe_delete(context, chat.id, message_id)


def forget_message(
    context: ContextTypes.DEFAULT_TYPE,
    message_id: int | None,
) -> None:
    """Ngừng quản lý tin nhắn quan trọng để bot không tự xóa sau này."""

    if not message_id:
        return

    for key in (_ACTIVE_MESSAGE_ID, _HOME_MESSAGE_ID):
        if _get_message_id(context, key) == message_id:
            context.user_data.pop(key, None)


async def delete_trigger_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Xóa đúng lệnh/nút chữ người dùng vừa gửi, không đụng tin nhắn khác."""

    if update.callback_query:
        return

    message = update.effective_message
    chat = update.effective_chat

    if message and chat:
        await _safe_delete(context, chat.id, message.message_id)


async def begin_screen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    delete_trigger: bool = True,
    clear_home: bool = False,
) -> None:
    """Chuẩn bị màn hình mới theo cách có chọn lọc.

    - Luôn chỉ xóa ACTIVE screen cũ.
    - Không xóa HOME card, trừ khi gọi /start với clear_home=True.
    - Không xóa thông tin giao hàng vì các tin đó đã được forget_message().
    """

    await delete_active_screen(update, context)

    if clear_home:
        await delete_home_card(update, context)

    if delete_trigger:
        await delete_trigger_message(update, context)


async def send_home_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    replace_existing: bool = True,
    **kwargs: Any,
) -> Message | None:
    """Gửi thẻ thông tin tài khoản.

    replace_existing=False được dùng riêng cho /start để không xóa bất kỳ
    tin nhắn cũ nào và không tạo khoảng trắng trong cuộc trò chuyện.
    """

    chat = update.effective_chat
    if not chat:
        return None

    if replace_existing:
        await delete_home_card(update, context)

    message = await context.bot.send_message(
        chat_id=chat.id,
        text=text,
        **kwargs,
    )

    _remember_message(context, _HOME_MESSAGE_ID, message)
    return message


async def send_screen_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    replace_existing: bool = True,
    **kwargs: Any,
) -> Message | None:
    """Gửi màn hình thao tác mới.

    Mặc định chỉ thay ACTIVE screen cũ. Với /start, replace_existing=False
    để gửi màn hình mới mà không xóa hoặc làm trắng cuộc trò chuyện.
    """

    chat = update.effective_chat
    if not chat:
        return None

    if replace_existing:
        await delete_active_screen(update, context)

    message = await context.bot.send_message(
        chat_id=chat.id,
        text=text,
        **kwargs,
    )

    _remember_message(context, _ACTIVE_MESSAGE_ID, message)
    return message


async def send_screen_photo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    photo: str,
    **kwargs: Any,
) -> Message | None:
    """Gửi QR/ảnh như một ACTIVE screen, không xóa các tin khác."""

    chat = update.effective_chat
    if not chat:
        return None

    await delete_active_screen(update, context)

    message = await context.bot.send_photo(
        chat_id=chat.id,
        photo=photo,
        **kwargs,
    )

    _remember_message(context, _ACTIVE_MESSAGE_ID, message)
    return message


async def track_callback_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Callback luôn edit đúng ACTIVE screen hiện tại thay vì tạo tin mới."""

    query = update.callback_query
    if query and query.message:
        _remember_message(context, _ACTIVE_MESSAGE_ID, query.message)


async def send_temporary_notice(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    seconds: float = 5.0,
    **kwargs: Any,
) -> None:
    """Thông báo ngắn tự xóa, không thay đổi HOME/ACTIVE screen."""

    chat = update.effective_chat
    if not chat:
        return

    message = await context.bot.send_message(
        chat_id=chat.id,
        text=text,
        **kwargs,
    )

    async def remove_later() -> None:
        await asyncio.sleep(seconds)
        await _safe_delete(context, chat.id, message.message_id)

    asyncio.create_task(remove_later())
