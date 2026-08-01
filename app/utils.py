from __future__ import annotations

import hashlib
import html
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from typing import Any


def escape_html(value: Any) -> str:
    return html.escape(str(value or ""), quote=False)


def format_vnd(value: Any) -> str:
    try:
        number = int(round(float(value or 0)))
    except (TypeError, ValueError):
        number = 0
    return f"{number:,}".replace(",", ".") + "đ"


def format_usd(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        number = 0
    return f"{number:,.3f} USD"


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFD", str(value or ""))
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    return re.sub(r"\s+", " ", text.lower()).strip()


def shorten(value: str, limit: int = 45) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_order_code() -> str:
    return "MMO" + datetime.now().strftime("%m%d%H%M") + secrets.token_hex(2).upper()


def make_idempotency_key(order_code: str) -> str:
    return f"purchase-{order_code}-{secrets.token_hex(8)}"


def product_token(product_id: str) -> str:
    return hashlib.sha1(product_id.encode("utf-8")).hexdigest()[:12]


def valid_email(value: str) -> bool:
    return bool(
        re.fullmatch(
            r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
            r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
            value.strip(),
        )
    )


# keywords, emoji fallback, tên hiển thị, slug lưu custom emoji
BRAND_RULES: list[tuple[tuple[str, ...], str, str, str]] = [
    (("codex",), "🧩", "Codex", "codex"),
    (("chatgpt", "chat gpt", "openai"), "🤖", "ChatGPT", "chatgpt"),
    (("claude",), "🟠", "Claude", "claude"),
    (("gemini",), "✨", "Gemini", "gemini"),
    (("veo",), "🎬", "Veo", "veo"),
    (("google one",), "🔷", "Google One", "google_one"),
    (("google drive", "drive"), "📁", "Google Drive", "google_drive"),
    (("youtube",), "▶️", "YouTube", "youtube"),
    (("netflix",), "🔴", "Netflix", "netflix"),
    (("canva",), "🖼️", "Canva", "canva"),
    (("adobe", "photoshop", "lightroom", "premiere"), "🎨", "Adobe", "adobe"),
    (("cursor",), "🖥️", "Cursor", "cursor"),
    (("deepseek",), "🐋", "DeepSeek", "deepseek"),
    (("grok", "xai", "x.ai"), "⚡", "Grok", "grok"),
    (("kling",), "🎞️", "Kling", "kling"),
    (("krea",), "🪄", "Krea", "krea"),
    (("openart", "open art"), "🖌️", "OpenArt", "openart"),
    (("suno",), "🎵", "Suno", "suno"),
    (("express vpn", "expressvpn", "hma", "vpn"), "🛡️", "VPN", "vpn"),
    (("duolingo",), "🦉", "Duolingo", "duolingo"),
    (("spotify",), "🎧", "Spotify", "spotify"),
    (("capcut",), "✂️", "CapCut", "capcut"),
    (("midjourney",), "⛵", "Midjourney", "midjourney"),
    (("perplexity",), "🔎", "Perplexity", "perplexity"),
    (("notion",), "📝", "Notion", "notion"),
    (("figma",), "🎛️", "Figma", "figma"),
    (("elevenlabs", "eleven labs"), "🔊", "ElevenLabs", "elevenlabs"),
    (("microsoft", "office", "windows"), "🪟", "Microsoft", "microsoft"),
    (("telegram",), "✈️", "Telegram", "telegram"),
    (("discord",), "🎮", "Discord", "discord"),
    (("zoom",), "📹", "Zoom", "zoom"),
    (("tiktok", "tik tok"), "🎵", "TikTok", "tiktok"),
    (("instagram",), "📸", "Instagram", "instagram"),
    (("facebook",), "📘", "Facebook", "facebook"),
    (("apple", "icloud"), "🍎", "Apple", "apple"),
]

BRAND_LABELS: dict[str, str] = {
    slug: label for _, _, label, slug in BRAND_RULES
}
BRAND_LABELS["other"] = "Khác"


def brand_visual(name: str) -> tuple[str, str, str]:
    """Trả về emoji fallback, tên hãng và slug từ tên sản phẩm."""
    normalized = normalize_text(name)

    for keywords, icon, label, slug in BRAND_RULES:
        if any(keyword in normalized for keyword in keywords):
            return icon, label, slug

    return "📦", "Khác", "other"
