from __future__ import annotations

from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.config import settings
from app.database import create_topup_request, get_user_language, upsert_user
from app.i18n import t
from app.services.content_service import render_content
from app.services.message_service import (
    begin_screen,
    send_screen_photo,
    send_screen_text,
    track_callback_message,
)
from app.utils import format_vnd, make_order_code


async def topup_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await begin_screen(update, context)
    user_for_lang = update.effective_user
    lang = get_user_language(user_for_lang.id) if user_for_lang else "vi"
    args = context.args or []

    if not args:
        text = render_content(
            "nap",
            lang,
            bank_id=settings.bank_id or "-",
            bank_account=settings.bank_account or "-",
            bank_account_name=settings.bank_account_name or "-",
        )
        await send_screen_text(update, context, text, parse_mode=ParseMode.HTML)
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
            ("Minimum top-up is 10,000đ." if lang == "en" else "最低充值金额为 10,000đ。" if lang == "zh" else "Số tiền nạp tối thiểu là 10.000đ."),
        )
        return

    user = update.effective_user
    if not user:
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
            "Hãy chuyển đúng số tiền và nội dung để tránh nhầm đơn."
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

        await send_screen_photo(
            update,
            context,
            qr_url,
            caption=text,
            parse_mode=ParseMode.HTML,
        )
    else:
        await send_screen_text(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
        )


async def topup_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    user = update.effective_user
    lang = get_user_language(user.id) if user else "vi"
    text = render_content(
        "nap",
        lang,
        bank_id=settings.bank_id or "-",
        bank_account=settings.bank_account or "-",
        bank_account_name=settings.bank_account_name or "-",
    )
    await update.callback_query.edit_message_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(t("home", lang), callback_data="home")]]),
    )
    await track_callback_message(update, context)
