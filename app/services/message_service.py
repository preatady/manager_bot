from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from telegram import Message, Update
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import ContextTypes


# Chỉ quản lý đúng 2 loại tin nhắn giao diện:
# 1) HOME: thẻ thông tin tài khoản, được giữ lại khi người dùng duyệt sản phẩm.
# 2) ACTIVE: màn hình đang thao tác như hãng, danh sách, chi tiết, đơn hàng, QR.
_HOME_MESSAGE_ID = "_home_message_id"
_ACTIVE_MESSAGE_ID = "_active_message_id"

# Callback Telegram có thể tới lần thứ hai khi người dùng bấm lại vì mạng chậm.
# State này nằm trong bot_data để mọi handler cùng dùng một khóa theo user.
_CALLBACK_LOCKS = "_smartops_callback_locks"
_CALLBACK_RECENT = "_smartops_callback_recent"
_CALLBACK_DEBOUNCE_SECONDS = 2.2
_CALLBACK_BUSY_TEXT = "⏳ Yêu cầu trước đang được xử lý. Vui lòng chờ một chút."

# Reply-keyboard gửi text message mới sau mỗi lần chạm, nên callback debounce
# không thể bảo vệ các nút như "Mua nhanh" / "Sản phẩm". Tách state riêng
# để một lần chạm lặp do lag không tạo hai request API hoặc hai màn hình.
_MESSAGE_ACTION_LOCKS = "_smartops_message_action_locks"
_MESSAGE_ACTION_RECENT = "_smartops_message_action_recent"
_MESSAGE_ACTION_DEBOUNCE_SECONDS = 2.8


@dataclass(slots=True)
class CallbackSlot:
    """Quyền xử lý một callback của một user.

    `lock` chỉ được cấp khi callback chưa trùng và user không có tác vụ khác đang
    chạy. Handler phải gọi `release()` trong finally.
    """

    lock: asyncio.Lock

    def release(self) -> None:
        if self.lock.locked():
            self.lock.release()


@dataclass(slots=True)
class MessageActionSlot:
    """Quyền xử lý một thao tác đến từ reply keyboard của một user."""

    lock: asyncio.Lock

    def release(self) -> None:
        if self.lock.locked():
            self.lock.release()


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


def _bad_request_contains(exc: BadRequest, *needles: str) -> bool:
    text = str(exc or "").lower()
    return any(needle.lower() in text for needle in needles)


async def safe_callback_answer(
    update: Update,
    text: str | None = None,
    *,
    show_alert: bool = False,
    cache_time: int = 0,
) -> bool:
    """Đóng spinner callback an toàn.

    Telegram chỉ cho callback sống trong thời gian ngắn. Callback cũ/đã answer
    không được phép biến thành lỗi toàn màn hình.
    """

    query = update.callback_query
    if not query:
        return False
    try:
        await query.answer(text=text, show_alert=show_alert, cache_time=cache_time)
        return True
    except (BadRequest, Forbidden, TelegramError):
        return False


async def acquire_callback_slot(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    debounce_seconds: float = _CALLBACK_DEBOUNCE_SECONDS,
    answer_immediately: bool = True,
) -> CallbackSlot | None:
    """Chống double-click và callback chạy chồng cho từng người dùng.

    - Cùng nút + cùng message trong khoảng debounce: bỏ qua an toàn.
    - Một thao tác khác đang chạy: không xếp hàng callback cũ phía sau, vì nó có
      thể ghi đè màn hình mới. Người dùng chỉ nhận thông báo ngắn.
    - Callback hợp lệ được cấp một lock và handler xử lý tuần tự.
    """

    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return None

    bot_data = context.application.bot_data
    locks: dict[int, asyncio.Lock] = bot_data.setdefault(_CALLBACK_LOCKS, {})
    recent: dict[int, tuple[str, float]] = bot_data.setdefault(_CALLBACK_RECENT, {})
    lock = locks.setdefault(int(user.id), asyncio.Lock())

    message_id = getattr(query.message, "message_id", 0) or 0
    fingerprint = f"{message_id}:{query.data or ''}"
    now = time.monotonic()
    previous = recent.get(int(user.id))

    if previous and previous[0] == fingerprint and now - previous[1] < debounce_seconds:
        await safe_callback_answer(update, _CALLBACK_BUSY_TEXT, cache_time=1)
        return None

    # Không queue callback mới phía sau callback đang chạy. Queue sẽ khiến một
    # click cũ edit lại UI sau khi click mới đã hoàn tất.
    if lock.locked():
        await safe_callback_answer(update, _CALLBACK_BUSY_TEXT, cache_time=1)
        return None

    recent[int(user.id)] = (fingerprint, now)
    await lock.acquire()

    if answer_immediately:
        await safe_callback_answer(update)

    # Dọn state cũ để bot chạy lâu không tăng bộ nhớ vô hạn.
    if len(recent) > 2000:
        threshold = now - 120.0
        stale_ids = [uid for uid, (_, ts) in recent.items() if ts < threshold]
        for uid in stale_ids:
            recent.pop(uid, None)
            if not locks.get(uid, asyncio.Lock()).locked():
                locks.pop(uid, None)

    return CallbackSlot(lock=lock)


async def acquire_message_action_slot(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    action_key: str,
    *,
    debounce_seconds: float = _MESSAGE_ACTION_DEBOUNCE_SECONDS,
) -> MessageActionSlot | None:
    """Chống bấm lặp đối với các nút ReplyKeyboard.

    ReplyKeyboard tạo ra hai message riêng nếu người dùng chạm hai lần. Không
    queue lần chạm thứ hai vì request cũ có thể hoàn tất muộn và ghi đè UI mới.
    Message lặp được xóa im lặng để cuộc chat không bị rác.
    """

    user = update.effective_user
    message = update.effective_message
    chat = update.effective_chat
    if not user or not message:
        return None

    bot_data = context.application.bot_data
    locks: dict[int, asyncio.Lock] = bot_data.setdefault(_MESSAGE_ACTION_LOCKS, {})
    recent: dict[int, tuple[str, float]] = bot_data.setdefault(_MESSAGE_ACTION_RECENT, {})
    user_id = int(user.id)
    lock = locks.setdefault(user_id, asyncio.Lock())
    now = time.monotonic()
    fingerprint = str(action_key or "menu").strip().lower()
    previous = recent.get(user_id)

    is_duplicate = bool(
        previous
        and previous[0] == fingerprint
        and now - previous[1] < max(0.2, float(debounce_seconds))
    )
    if is_duplicate or lock.locked():
        if chat:
            await _safe_delete(context, int(chat.id), int(message.message_id))
        return None

    recent[user_id] = (fingerprint, now)
    await lock.acquire()

    # Dọn state cũ để bot chạy lâu không tăng bộ nhớ vô hạn.
    if len(recent) > 2000:
        threshold = now - 120.0
        stale_ids = [uid for uid, (_, ts) in recent.items() if ts < threshold]
        for uid in stale_ids:
            recent.pop(uid, None)
            stale_lock = locks.get(uid)
            if stale_lock is not None and not stale_lock.locked():
                locks.pop(uid, None)

    return MessageActionSlot(lock=lock)


async def safe_edit_screen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    fallback_to_new: bool = True,
    **kwargs: Any,
) -> Message | None:
    """Edit màn hình callback nhưng không phá UI khi người dùng bấm hai lần.

    `Message is not modified` được coi là thành công. Nếu message cũ đã bị xóa
    hoặc không còn edit được, bot gửi một ACTIVE screen mới thay vì biến nội
    dung hiện tại thành thông báo lỗi.
    """

    query = update.callback_query
    if not query:
        return await send_screen_text(
            update,
            context,
            text,
            replace_existing=False,
            **kwargs,
        )

    try:
        result = await query.edit_message_text(text, **kwargs)
        await track_callback_message(update, context)
        return result if isinstance(result, Message) else query.message
    except BadRequest as exc:
        if _bad_request_contains(exc, "message is not modified"):
            await track_callback_message(update, context)
            return query.message

        recoverable = _bad_request_contains(
            exc,
            "message to edit not found",
            "message can't be edited",
            "message can not be edited",
            "message identifier is not specified",
            "message_id_invalid",
        )
        if not fallback_to_new or not recoverable:
            raise
    except (Forbidden, TelegramError):
        # Lỗi mạng có thể xảy ra sau khi Telegram đã edit thành công. Không gửi
        # thêm message mới vì sẽ tạo bản sao; để router báo ngắn và người dùng
        # bấm lại trên UI hiện tại.
        raise

    return await send_screen_text(
        update,
        context,
        text,
        replace_existing=False,
        **kwargs,
    )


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
    """Gửi thẻ thông tin tài khoản."""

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
    """Gửi ACTIVE screen mới theo kiểu atomic UI swap.

    Màn hình cũ chỉ bị xóa SAU KHI Telegram đã gửi màn hình mới thành công.
    Nhờ vậy /nap hoặc các menu khác không thể rơi vào trạng thái màn hình trắng
    nếu Telegram/network/template gặp lỗi giữa chừng.
    """

    chat = update.effective_chat
    if not chat:
        return None

    old_message_id = (
        _get_message_id(context, _ACTIVE_MESSAGE_ID)
        if replace_existing
        else None
    )

    message = await context.bot.send_message(
        chat_id=chat.id,
        text=text,
        **kwargs,
    )

    _remember_message(context, _ACTIVE_MESSAGE_ID, message)

    if old_message_id and old_message_id != message.message_id:
        await _safe_delete(context, chat.id, old_message_id)

    return message


async def send_screen_photo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    photo: str,
    **kwargs: Any,
) -> Message | None:
    """Gửi QR/ảnh theo kiểu atomic UI swap.

    Đặc biệt quan trọng cho /nap: VietQR hoặc Telegram lỗi tải ảnh sẽ không làm
    ACTIVE screen cũ biến mất trước khi fallback text được gửi.
    """

    chat = update.effective_chat
    if not chat:
        return None

    old_message_id = _get_message_id(context, _ACTIVE_MESSAGE_ID)

    message = await context.bot.send_photo(
        chat_id=chat.id,
        photo=photo,
        **kwargs,
    )

    _remember_message(context, _ACTIVE_MESSAGE_ID, message)

    if old_message_id and old_message_id != message.message_id:
        await _safe_delete(context, chat.id, old_message_id)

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
