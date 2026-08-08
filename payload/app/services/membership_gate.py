from __future__ import annotations

import html
import sqlite3
from typing import Any
from urllib.parse import urlparse

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from app.admin import repository as repo
from app.i18n import LANGUAGES


_TRUE_VALUES = {"1", "true", "yes", "on", "enabled", "enable"}
_ADMIN_STATUSES = {"creator", "administrator"}
_MEMBER_STATUSES = {"creator", "administrator", "member"}


def _read_setting(key: str, default: str = "") -> str:
    try:
        return repo.get_setting(key, default)
    except sqlite3.OperationalError:
        try:
            repo.initialize_admin_database()
            return repo.get_setting(key, default)
        except Exception:
            return default


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in _TRUE_VALUES


def re_full_username(value: str) -> bool:
    if not (5 <= len(value) <= 64):
        return False
    return all(ch.isalnum() or ch == "_" for ch in value)


def normalize_chat_ref(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""

    if raw.startswith(("https://", "http://")):
        parsed = urlparse(raw)
        host = parsed.netloc.lower().split(":", 1)[0]
        if host not in {"t.me", "telegram.me", "www.t.me", "www.telegram.me"}:
            raise ValueError("Chat kiểm tra phải là @username, Chat ID hoặc link t.me công khai.")
        path = parsed.path.strip("/")
        if not path or path.startswith("+") or path.startswith("joinchat/"):
            raise ValueError(
                "Link mời riêng không dùng để xác minh thành viên. "
                "Hãy nhập Chat ID dạng -100... ở ô kênh/nhóm và để link mời ở ô Link tham gia."
            )
        username = path.split("/", 1)[0].strip()
        if not username:
            raise ValueError("Không đọc được username Telegram từ link.")
        return f"@{username.lstrip('@')}"

    if raw.lower().startswith(("t.me/", "telegram.me/")):
        return normalize_chat_ref("https://" + raw)

    if raw.startswith("@"):
        username = raw[1:].strip()
        if not username:
            raise ValueError("Username Telegram đang trống.")
        return f"@{username}"

    numeric = raw[1:] if raw.startswith("-") else raw
    if numeric.isdigit():
        return raw

    if re_full_username(raw):
        return f"@{raw}"

    raise ValueError("Kênh/nhóm không hợp lệ. Dùng @username hoặc Chat ID dạng -100...")


def normalize_join_url(value: str, *, chat_ref: str = "") -> str:
    raw = str(value or "").strip()
    if not raw and str(chat_ref or "").startswith("@"):
        return "https://t.me/" + str(chat_ref)[1:]
    if not raw:
        return ""
    if raw.lower().startswith(("t.me/", "telegram.me/")):
        raw = "https://" + raw

    parsed = urlparse(raw)
    host = parsed.netloc.lower().split(":", 1)[0]
    if parsed.scheme not in {"http", "https"} or host not in {
        "t.me", "telegram.me", "www.t.me", "www.telegram.me",
    }:
        raise ValueError("Link tham gia phải là link Telegram, ví dụ https://t.me/tenkenh.")
    return parsed._replace(scheme="https").geturl()


def _chat_target(value: str) -> str | int:
    raw = str(value or "").strip()
    if raw and raw.lstrip("-").isdigit():
        try:
            return int(raw)
        except ValueError:
            return raw
    return raw


def membership_gate_config() -> dict[str, Any]:
    enabled = _truthy(_read_setting("membership_gate_enabled", "0"))
    chat_ref = _read_setting("membership_gate_chat_ref", "").strip()
    chat_id = _read_setting("membership_gate_chat_id", "").strip()
    join_url = _read_setting("membership_gate_join_url", "").strip()
    label = _read_setting("membership_gate_label", "").strip()

    if not join_url:
        try:
            join_url = normalize_join_url("", chat_ref=chat_ref)
        except ValueError:
            join_url = ""

    return {
        "enabled": bool(enabled),
        "chat_ref": chat_ref,
        "chat_id": chat_id,
        "join_url": join_url,
        "label": label or "kênh/nhóm cộng đồng",
        "configured": bool(chat_ref and (chat_id or chat_ref) and join_url),
    }


async def verify_membership_chat(bot: Bot, chat_ref: str) -> dict[str, Any]:
    target = _chat_target(chat_ref)
    if target in {"", 0}:
        raise ValueError("Chưa nhập kênh/nhóm cần tham gia.")

    try:
        chat = await bot.get_chat(target)
    except Exception as exc:
        raise ValueError(f"Bot không truy cập được kênh/nhóm này: {exc}") from exc

    me = await bot.get_me()
    try:
        bot_member = await bot.get_chat_member(chat.id, me.id)
    except Exception as exc:
        raise ValueError(f"Không kiểm tra được quyền của bot trong kênh/nhóm: {exc}") from exc

    status = str(getattr(bot_member, "status", "") or "").lower()
    if status not in _ADMIN_STATUSES:
        raise ValueError(
            "Bot bán hàng phải được thêm làm Admin của kênh/nhóm này "
            "thì Telegram mới cho xác minh thành viên khách hàng."
        )

    title = str(getattr(chat, "title", "") or getattr(chat, "full_name", "") or "").strip()
    username = str(getattr(chat, "username", "") or "").strip()
    return {
        "chat_id": int(chat.id),
        "title": title,
        "username": username,
        "bot_status": status,
    }


async def check_user_membership(
    bot: Bot,
    user_id: int,
    *,
    config: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    cfg = config or membership_gate_config()
    if not cfg.get("enabled"):
        return True, "disabled"
    if not cfg.get("configured"):
        return False, "configuration_error"

    target_raw = str(cfg.get("chat_id") or cfg.get("chat_ref") or "").strip()
    if not target_raw:
        return False, "configuration_error"

    try:
        member = await bot.get_chat_member(_chat_target(target_raw), int(user_id))
    except Exception:
        return False, "verification_error"

    status = str(getattr(member, "status", "") or "").lower()
    if status in _MEMBER_STATUSES:
        return True, status
    if status == "restricted" and bool(getattr(member, "is_member", False)):
        return True, status
    return False, status or "not_member"


def _lang(lang: str) -> str:
    value = str(lang or "").strip().lower()
    return value if value in LANGUAGES else "vi"


def membership_gate_text(config: dict[str, Any], lang: str = "vi") -> str:
    lang = _lang(lang)
    label = html.escape(str(config.get("label") or "kênh/nhóm cộng đồng"))

    if lang == "en":
        return (
            "🔒 <b>MEMBERSHIP REQUIRED</b>\n\n"
            f"To continue using the bot, please join <b>{label}</b>.\n\n"
            "1. Tap <b>Join channel/group</b>\n"
            "2. Come back here and tap <b>I've joined</b>\n\n"
            "The bot will verify automatically. No screenshot is needed."
        )
    if lang == "zh":
        return (
            "🔒 <b>需要加入频道/群组</b>\n\n"
            f"继续使用机器人前，请先加入 <b>{label}</b>。\n\n"
            "1. 点击 <b>加入频道/群组</b>\n"
            "2. 返回这里并点击 <b>我已加入</b>\n\n"
            "机器人会自动验证，无需发送截图。"
        )
    return (
        "🔒 <b>XÁC MINH THÀNH VIÊN</b>\n\n"
        f"Để tiếp tục sử dụng bot, bạn cần tham gia <b>{label}</b>.\n\n"
        "1. Bấm <b>Tham gia kênh/nhóm</b>\n"
        "2. Quay lại đây và bấm <b>Đã tham gia</b>\n\n"
        "Bot sẽ tự kiểm tra, không cần gửi ảnh xác nhận."
    )


def membership_gate_keyboard(
    config: dict[str, Any],
    lang: str = "vi",
) -> InlineKeyboardMarkup:
    lang = _lang(lang)
    join_url = str(config.get("join_url") or "").strip()
    labels = {
        "vi": ("📢 Tham gia kênh/nhóm", "✅ Đã tham gia"),
        "en": ("📢 Join channel/group", "✅ I've joined"),
        "zh": ("📢 加入频道/群组", "✅ 我已加入"),
    }
    join_text, check_text = labels[lang]

    rows: list[list[InlineKeyboardButton]] = []
    if join_url:
        rows.append([InlineKeyboardButton(join_text, url=join_url)])
    rows.append([InlineKeyboardButton(check_text, callback_data="membership:check")])
    return InlineKeyboardMarkup(rows)


def membership_check_message(reason: str, lang: str = "vi") -> str:
    lang = _lang(lang)
    technical = reason in {"configuration_error", "verification_error"}
    if technical:
        return {
            "vi": "Chưa thể xác minh thành viên lúc này. Vui lòng thử lại sau hoặc liên hệ hỗ trợ.",
            "en": "Membership verification is temporarily unavailable. Please try again later or contact support.",
            "zh": "暂时无法验证成员身份，请稍后重试或联系支持。",
        }[lang]
    return {
        "vi": "Mình chưa thấy bạn trong kênh/nhóm. Hãy tham gia trước rồi bấm lại “Đã tham gia”.",
        "en": "I can't see you in the channel/group yet. Join first, then tap “I've joined” again.",
        "zh": "暂时没有检测到你已加入。请先加入，然后再次点击“我已加入”。",
    }[lang]
