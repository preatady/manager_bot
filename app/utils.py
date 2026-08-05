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


def compact_product_name(value: str, limit: int = 28) -> str:
    """Tạo tên ngắn, dễ quét trên inline keyboard Telegram mobile.

    Tên upstream thường chứa cả mô tả bán hàng, điều kiện bảo hành và câu
    marketing. Những phần đó vẫn còn nguyên ở trang chi tiết; button chỉ giữ
    phần định danh sản phẩm để chừa chỗ cho giá và tồn kho.
    """
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return "SẢN PHẨM"

    # Tên đã đủ ngắn thì giữ nguyên. Chỉ "smart compact" khi thực sự vượt
    # giới hạn để không vô tình đổi casing/nội dung của những tên vốn đã đẹp.
    limit = max(8, int(limit))
    if len(text) <= limit:
        return text

    # Chuẩn hóa các tên/viết tắt thường gặp trước khi rút gọn.
    replacements = (
        (r"\bCHAT\s*GPT\b", "GPT"),
        (r"\bCHATGPT\b", "GPT"),
        (r"\bZOOM\s+ZOOM\b", "ZOOM"),
        (r"\bCDK\s+CODE\s+GPT\s+PLUS\b", "GPT PLUS CDK"),
        (r"\bCDK\s+GPT\s+PLUS\b", "GPT PLUS CDK"),
        (r"\bACCOUNT\s+", ""),
        (r"\bTÀI\s+KHOẢN\b", "ACC"),
        (r"\bLOGIN\s+EMAIL\b", "EMAIL"),
        (r"\bFULL\s+BẢO\s+HÀNH\b", "BHF"),
        (r"\bBẢO\s+HÀNH\b", "BH"),
        (r"\b1TH\b", "1 THÁNG"),
        (r"\bHẠN\s+LÊN\s+ĐẾN\b", ""),
        (r"\bHÀNG\s+INAPP\b", "INAPP"),
        (r"\bHÀNG\s+MAIL\b", "MAIL"),
        (r"\bDẠNG\s+JSON\s+DÙNG\s+ADD\b", "JSON"),
        (r"\bBYBASS\b", "BYPASS"),
        (r"\bKEY\s+RETAIL\s+KEY\s+WINDOWS\b", "WINDOWS KEY"),
        (r"\bLINH\s*-\s*", ""),
        (r"\bOPEN\s+ART\b", "OPENART"),
        (r"\bMAIL\s+ICLOUD/GMAIL\b", "ICLOUD/GMAIL"),
        (r"\bMAIL\s+ICLOUD/HOTMAIL\b", "ICLOUD/HOTMAIL"),
        (r"\bREG\s+SẴN\s+BẰNG\s+@?GMAIL\b", "GMAIL"),
        (r"\bTỶ\s+LỆ\s+TRIAL\s+CAO\b", "TRIAL CAO"),
        (r"\bIDEAL\s+TRÂU\s+BÒ\b", "IDEAL"),
        (r"\bAPPLE\s+PAY\s+100%\b", "APPLE PAY"),
        (r"\bTHẺ\s+VIỆT\s+HÀNG\s+GMAIL\b", "THẺ VIỆT"),
        (r"\bKÈM\s+MAIL\s+GỐC\b", "MAIL GỐC"),
        (r"\bINAPP\s+HOTMAIL\b", "INAPP"),
        (r"\(\s*INAPP\s*\)", "INAPP"),
        (r"\bAUTO\s+RENEW\b", "RENEW"),
        (r"\bCÓ\s+(\d+[Kk]?)\s+CREDITS?\b", r"\1 CREDIT"),
    )
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

    # Một số tên dài chèn câu so sánh model vào giữa tên sản phẩm. Khi đã
    # vượt giới hạn, giữ phần định danh chính thay vì cắt ngang ở "SONN…".
    text = re.sub(r"\bSAME\s+VỚI\s+SONNET\s+[\d.]+\b.*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bMINIMAX\s+M3\s+VỚI\s+KIMI\s+2\.7\b", "MINIMAX M3 + KIMI 2.7", text, flags=re.IGNORECASE)

    # Với GPT trial, cách đọc "GPT PLUS TRIAL 1 THÁNG" ngắn và tự nhiên hơn.
    text = re.sub(
        r"\bGPT\s+PLUS\s+(\d+\s*THÁNG)\s+TRIAL\b",
        r"GPT PLUS TRIAL \1",
        text,
        flags=re.IGNORECASE,
    )

    # Bỏ các đoạn diễn giải dài; thông tin đầy đủ vẫn hiển thị ở product detail.
    text = re.sub(r",.*$", "", text)
    noise_patterns = (
        r"\b100%\s+PAY\s+APPLE\s+PAY\b",
        r"\bNÂNG\s+ĐƯỢC\s+CHÍNH\s+CHỦ\b",
        r"\bNÂNG\s+CẤP\s+CHÍNH\s+CHỦ\b",
        r"\bCÓ\s+THỂ\s+DÙNG\s+ĐƯỢC\b",
        r"\bĐỌC\s+MÔ\s+TẢ\b",
        r"\bCÓ\s+HD\b",
        r"\bHÀNG\s+TRICK\b",
        r"\bSIÊU\s+TRÂU\b",
        r"\bFULL\b",
        r"\bCẤP\s+SẴN\b",
        r"\bPROMO\b",
        r"\bV\.V\b",
    )
    for pattern in noise_patterns:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)

    # Warranty là thông tin chi tiết, không phải định danh sản phẩm. Bỏ khỏi
    # button để ưu tiên tên + giá + tồn kho; trang detail vẫn giữ nguyên.
    text = re.sub(
        r"\s*-\s*(?:KBH|BHF|BH\s*[^-]*)\s*$",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # Một số nguồn lặp warranty ở giữa tên rồi lại thêm suffix warranty.
    text = re.sub(r"\b(?:KBH|BHF|BH\s*\d+\s*(?:D|DAY|H|NGÀY|THÁNG)?)\b", "", text, flags=re.IGNORECASE)

    # Nếu vẫn dài, bỏ các từ bán hàng ít giá trị trước khi cắt bằng dấu ….
    if len(text) > limit:
        low_priority = (
            r"\bCÁ\s+NHÂN\b",
            r"\bCÓ\s+THỂ\b",
            r"\bDÙNG\b",
            r"\bĐƯỢC\b",
            r"\bHÀNG\b",
            r"\bDATE\s+[0-9/\-]+\b",
            r"\bHOTMAIL\b",
            r"\bPHONE\b",
        )
        for pattern in low_priority:
            text = re.sub(pattern, "", text, flags=re.IGNORECASE)

    if len(text) > limit:
        # Các brand đã có custom emoji riêng nên có thể rút ngắn thêm mà vẫn
        # dễ nhận diện trên UI mobile.
        text = re.sub(r"\bMICROSOFT\s+365\b", "MS 365", text, flags=re.IGNORECASE)
        text = re.sub(r"\bSUPER\s+GROK\b", "GROK SUPER", text, flags=re.IGNORECASE)

    text = re.sub(r"\s*-\s*$", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -")
    text = text.upper()
    return shorten(text, limit)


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


# Canonical brand family mapping.
# Product/sub-brand names that share the same public brand identity are merged
# to one icon slug so the same custom emoji is reused consistently.
BRAND_SLUG_ALIASES: dict[str, str] = {
    "codex": "chatgpt",
    "openai": "chatgpt",
    "sora": "chatgpt",
    "gpt": "chatgpt",
    "veo": "gemini",
    "google_ai": "gemini",
    "google_ai_pro": "gemini",
    "google_ai_ultra": "gemini",
    "flow": "gemini",
    "sonnet": "claude",
    "opus": "claude",
    "anthropic": "claude",
    "claude_code": "claude",
    "nitro": "discord",
    "photoshop": "adobe",
    "lightroom": "adobe",
    "premiere": "adobe",
    "acrobat": "adobe",
    "creative_cloud": "adobe",
    "office": "microsoft",
    "office_365": "microsoft",
    "microsoft_365": "microsoft",
    "onedrive": "microsoft",
    "copilot": "microsoft",
    "icloud": "apple",
    "apple_music": "apple",
    "youtube_music": "youtube",
    "outlook": "microsoft",
    "hma": "vpn",
    "hidemyass": "vpn",
}

def canonical_brand_slug(slug: str | None) -> str:
    value = normalize_text(slug or "").replace(" ", "_")
    return BRAND_SLUG_ALIASES.get(value, value)

# keywords, emoji fallback, tên hiển thị, slug lưu custom emoji
BRAND_RULES: list[tuple[tuple[str, ...], str, str, str]] = [
    # Tên sản phẩm đôi khi nhắc brand khác trong phần mô tả (ví dụ "same với
    # Sonnet"). Các brand định danh mạnh phải đứng trước family rule rộng để
    # tránh gắn nhầm logo chỉ vì một từ so sánh nằm ở cuối tên.
    (("minimax",), "🧠", "MiniMax", "minimax"),
    (("kimi", "moonshot ai"), "🌙", "Kimi / Moonshot AI", "kimi"),
    (("x premium", "twitter premium", "twitter blue"), "𝕏", "X / Twitter", "x"),

    # OpenAI family: Codex/Sora/GPT share the same canonical OpenAI/ChatGPT icon.
    (("codex", "chatgpt", "chat gpt", "openai", "gpt plus", "gpt pro", "gpt-", "sora"), "🤖", "OpenAI / ChatGPT", "chatgpt"),
    # Anthropic family.
    (("claude", "sonnet", "opus", "anthropic", "claude code"), "🟠", "Claude", "claude"),
    # Google AI family: Veo is a Google DeepMind model and is surfaced in Gemini/Flow.
    (("gemini", "google ai pro", "google ai ultra", "google ai studio", "ai pro 18", "ai ultra", "veo", "google flow", "flow ai"), "✨", "Gemini / Google AI", "gemini"),
    # Google account/workspace products are kept separate from Gemini so a
    # Gemini star is not falsely presented as the Gmail/Workspace brand.
    (("gsuite", "g suite", "google workspace", "gmail"), "🔵", "Google / Workspace", "google_workspace"),
    (("google one", "googleone"), "🔷", "Google One", "google_one"),
    (("google drive", "gdrive"), "📁", "Google Drive", "google_drive"),
    (("youtube music",), "▶️", "YouTube", "youtube"),
    (("youtube", "youtube premium", "yt premium"), "▶️", "YouTube", "youtube"),

    (("netflix",), "🔴", "Netflix", "netflix"),
    (("canva", "canva pro"), "🖼️", "Canva", "canva"),
    (("adobe", "photoshop", "lightroom", "premiere", "creative cloud", "acrobat"), "🎨", "Adobe", "adobe"),
    (("cursor", "cursor pro"), "🖥️", "Cursor", "cursor"),
    (("kiro",), "🟧", "Kiro / AWS", "kiro"),
    (("deepseek",), "🐋", "DeepSeek", "deepseek"),
    (("grok", "xai", "x.ai"), "⚡", "Grok / xAI", "grok"),
    (("kling", "kling ai"), "🎞️", "Kling", "kling"),
    (("krea", "krea ai"), "🪄", "Krea", "krea"),
    (("openart", "open art"), "🖌️", "OpenArt", "openart"),
    (("suno", "suno ai"), "🎵", "Suno", "suno"),
    (("meitu",), "🪄", "Meitu", "meitu"),

    # Exact VPN brands first; generic VPN remains a category, not a fake logo.
    (("express vpn", "expressvpn"), "🛡️", "ExpressVPN", "expressvpn"),
    (("nordvpn", "nord vpn"), "🛡️", "NordVPN", "nordvpn"),
    (("surfshark",), "🛡️", "Surfshark", "surfshark"),
    (("hidemyass", "hide my ass", "hma", "vpn"), "🛡️", "VPN", "vpn"),

    (("duolingo", "duolingo max", "super duolingo"), "🦉", "Duolingo", "duolingo"),
    (("spotify", "spotify premium"), "🎧", "Spotify", "spotify"),
    (("capcut", "cap cut", "capcut pro"), "✂️", "CapCut", "capcut"),
    (("midjourney", "mid journey"), "⛵", "Midjourney", "midjourney"),
    (("perplexity", "perplexity pro"), "🔎", "Perplexity", "perplexity"),
    (("notion", "notion ai"), "📝", "Notion", "notion"),
    (("figma",), "🎛️", "Figma", "figma"),
    (("elevenlabs", "eleven labs"), "🔊", "ElevenLabs", "elevenlabs"),
    (("microsoft", "office 365", "microsoft 365", "windows", "onedrive", "copilot", "outlook"), "🪟", "Microsoft", "microsoft"),
    (("linkedin", "linked in"), "💼", "LinkedIn", "linkedin"),
    (("scribd",), "📚", "Scribd", "scribd"),
    (("telegram", "telegram premium"), "✈️", "Telegram", "telegram"),
    (("discord", "discord nitro", "nitro"), "🎮", "Discord", "discord"),
    (("zoom", "zoom pro"), "📹", "Zoom", "zoom"),
    (("tiktok", "tik tok"), "🎵", "TikTok", "tiktok"),
    (("instagram", "insta"), "📸", "Instagram", "instagram"),
    (("facebook", "fb premium"), "📘", "Facebook", "facebook"),
    (("apple", "icloud", "apple music", "apple one"), "🍎", "Apple", "apple"),
]


BRAND_LABELS: dict[str, str] = {slug: label for _, _, label, slug in BRAND_RULES}
BRAND_LABELS.update({
    "expressvpn": "ExpressVPN", "nordvpn": "NordVPN", "surfshark": "Surfshark"
})
BRAND_LABELS["other"] = "Khác"

def brand_visual(name: str) -> tuple[str, str, str]:
    normalized = normalize_text(name)
    for keywords, icon, label, slug in BRAND_RULES:
        if any(keyword in normalized for keyword in keywords):
            return icon, label, canonical_brand_slug(slug)
    return "📦", "Khác", "other"



def brand_fallback_icon(slug: str | None, default: str = "📦") -> str:
    """Emoji Unicode fallback cho brand slug khi custom emoji không khả dụng."""
    canonical = canonical_brand_slug(slug)
    for _keywords, icon, _label, rule_slug in BRAND_RULES:
        if canonical_brand_slug(rule_slug) == canonical:
            return icon
    return default
