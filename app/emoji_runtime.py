from __future__ import annotations

# None = chưa biết, thử custom emoji khi có mapping.
# True = Telegram đã chấp nhận custom emoji của bot-owner trong process hiện tại.
# False = Telegram đã từ chối; toàn bộ UI tự chuyển về Unicode fallback.
_custom_emoji_supported: bool | None = None


def custom_emoji_allowed() -> bool:
    return _custom_emoji_supported is not False


def custom_emoji_status() -> bool | None:
    return _custom_emoji_supported


def mark_custom_emoji_supported(value: bool) -> None:
    global _custom_emoji_supported
    _custom_emoji_supported = bool(value)
