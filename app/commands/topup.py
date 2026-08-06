from __future__ import annotations

import logging
from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from app.config import settings
from app.database import create_topup_request, get_user_language, upsert_user
from app.i18n import t
from app.services.content_service import default_content, render_content
from app.services.message_service import (
    delete_trigger_message,
    send_screen_photo,
    send_screen_text,
    track_callback_message,
)
from app.utils import format_vnd, make_order_code

logger = logging.getLogger(__name__)


def _topup_guide(lang: str) -> str:
    """Luôn trả về nội dung /nap hợp lệ, kể cả template DB bị trống/lỗi."""
    values = {
        "bank_id": settings.bank_id or "-",
        "bank_account": settings.bank_account or "-",
        "bank_account_name": settings.bank_account_name or "-",
    }
    text = render_content("nap", lang, **values)
    if text and text.strip():
        return text
    return default_content("nap", lang).format_map(values)


async def _send_topup_guide(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    lang: str,
) -> None:
    text = _topup_guide(lang)
    try:
        await send_screen_text(update, context, text, parse_mode=ParseMode.HTML)
    except (BadRequest, TelegramError):
        # Nếu template tùy chỉnh chứa HTML lỗi thì vẫn phải trả lời người dùng.
        logger.exception("Không gửi được template /nap dạng HTML; dùng nội dung an toàn")
        safe_text = (
            "💳 Nạp tiền\n\n"
            "Dùng: /nap SỐ_TIỀN\n"
            "Ví dụ: /nap 100000\n\n"
            f"🏦 Ngân hàng: {settings.bank_id or '-'}\n"
            f"💳 Số tài khoản: {settings.bank_account or '-'}\n"
            f"👤 Chủ tài khoản: {settings.bank_account_name or '-'}"
        )
        await send_screen_text(update, context, safe_text)


async def topup_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    # Không xóa màn hình hiện tại trước khi đã chắc chắn gửi được màn hình nạp.
    # Đây là nguyên nhân gây hiện tượng "bấm Nạp tiền -> tin cũ biến mất -> không có tin mới"
    # khi Telegram/DB/template gặp lỗi tạm thời.
    user_for_lang = update.effective_user
    lang = get_user_language(user_for_lang.id) if user_for_lang else "vi"
    args = context.args or []

    # /nap không có số tiền -> luôn hiện hướng dẫn, tuyệt đối không im lặng.
    if not args:
        await _send_topup_guide(update, context, lang)
        await delete_trigger_message(update, context)
        return

    raw_amount = "".join(character for character in args[0] if character.isdigit())

    try:
        amount = int(raw_amount)
    except ValueError:
        amount = 0

    if amount < 10_000:
        await send_screen_text(
            update,
            context,
            (
                "Minimum top-up is 10,000đ."
                if lang == "en"
                else "最低充值金额为 10,000đ。"
                if lang == "zh"
                else "Số tiền nạp tối thiểu là 10.000đ."
            ),
        )
        await delete_trigger_message(update, context)
        return

    user = update.effective_user
    if not user:
        await send_screen_text(update, context, "Không xác định được tài khoản Telegram. Vui lòng gửi /start rồi thử lại.")
        await delete_trigger_message(update, context)
        return

    upsert_user(user.id, user.full_name, user.username)

    generated_code = settings.topup_prefix + make_order_code()[3:]
    request = create_topup_request(generated_code, user.id, amount)
    request_code = str(request.get("request_code") or generated_code)
    transfer_content = f"{request_code} {user.id}"

    if lang == "en":
        text = (
            "💳 <b>TOP-UP INFORMATION</b>\n\n"
            f"💰 Amount: <b>{format_vnd(amount)}</b>\n"
            f"📝 Transfer content: <code>{transfer_content}</code>\n\n"
            f"🏦 Bank: <b>{settings.bank_id or '-'}</b>\n"
            f"💳 Account: <code>{settings.bank_account or '-'}</code>\n"
            f"👤 Account name: <b>{settings.bank_account_name or '-'}</b>\n\n"
            "Transfer the exact amount and content shown above."
        )
    elif lang == "zh":
        text = (
            "💳 <b>充值信息</b>\n\n"
            f"💰 金额：<b>{format_vnd(amount)}</b>\n"
            f"📝 转账备注：<code>{transfer_content}</code>\n\n"
            f"🏦 银行：<b>{settings.bank_id or '-'}</b>\n"
            f"💳 账号：<code>{settings.bank_account or '-'}</code>\n"
            f"👤 户名：<b>{settings.bank_account_name or '-'}</b>\n\n"
            "请严格按照显示的金额和备注进行转账。"
        )
    else:
        text = (
            "💳 <b>THÔNG TIN NẠP TIỀN</b>\n\n"
            f"💰 Số tiền: <b>{format_vnd(amount)}</b>\n"
            f"📝 Nội dung: <code>{transfer_content}</code>\n\n"
            f"🏦 Ngân hàng: <b>{settings.bank_id or 'Chưa cấu hình'}</b>\n"
            f"💳 Số tài khoản: <code>{settings.bank_account or 'Chưa cấu hình'}</code>\n"
            f"👤 Chủ tài khoản: <b>{settings.bank_account_name or 'Chưa cấu hình'}</b>\n\n"
            "Vui lòng chuyển đúng số tiền và nội dung để giao dịch được ghi nhận chính xác."
        )

    if settings.is_bank_configured:
        qr_url = (
            f"https://img.vietqr.io/image/"
            f"{quote_plus(settings.bank_id)}-"
            f"{quote_plus(settings.bank_account)}-compact2.png"
            f"?amount={amount}"
            f"&addInfo={quote_plus(transfer_content)}"
            f"&accountName={quote_plus(settings.bank_account_name)}"
        )

        try:
            await send_screen_photo(
                update,
                context,
                qr_url,
                caption=text,
                parse_mode=ParseMode.HTML,
            )
            await delete_trigger_message(update, context)
            return
        except (BadRequest, TelegramError):
            # VietQR/Telegram lỗi tải ảnh không được phép làm /nap im lặng.
            logger.exception("Không gửi được QR VietQR; fallback sang text")

    await send_screen_text(
        update,
        context,
        text,
        parse_mode=ParseMode.HTML,
    )
    await delete_trigger_message(update, context)


async def topup_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"
    text = _topup_guide(lang)
    query = update.callback_query
    if not query:
        return

    try:
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(t("home", lang), callback_data="home")]]
            ),
        )
        await track_callback_message(update, context)
    except (BadRequest, TelegramError):
        # Callback có thể xuất phát từ message không edit-text được hoặc template HTML lỗi.
        logger.exception("Không edit được màn hình nạp tiền; gửi màn hình mới")
        await _send_topup_guide(update, context, lang)
