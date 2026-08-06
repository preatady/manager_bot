from __future__ import annotations

from html import escape
from typing import Any

from app.config import settings
from app.database import get_bot_content
from app.i18n import normalize_language


DEFAULT_CONTENT: dict[str, dict[str, str]] = {
    "start": {
        "vi": "👋 <b>Xin chào {user_name}</b>\n\n💳 Số dư: <b>{balance}</b>\n🆔 ID: <code>{telegram_id}</code>\n\nChọn chức năng bên dưới để bắt đầu.\n💬 Hỗ trợ: {support_username}",
        "en": "👋 <b>Hello {user_name}</b>\n\n💳 Balance: <b>{balance}</b>\n🆔 ID: <code>{telegram_id}</code>\n\nChoose an action below to get started.\n💬 Support: {support_username}",
        "zh": "👋 <b>你好 {user_name}</b>\n\n💳 余额：<b>{balance}</b>\n🆔 ID：<code>{telegram_id}</code>\n\n请选择下方功能开始。\n💬 客服：{support_username}",
    },
    "products": {
        "vi": "🛍 <b>Sản phẩm</b>\n\nHiện có <b>{category_count}</b> thương hiệu. Chọn thương hiệu bạn cần bên dưới 👇",
        "en": "🛍 <b>Products</b>\n\n<b>{category_count}</b> brands are available. Choose one below 👇",
        "zh": "🛍 <b>商品</b>\n\n当前有 <b>{category_count}</b> 个品牌，请在下方选择 👇",
    },
    "hot": {
        "vi": "🔥 <b>Sản phẩm nổi bật</b>\n\nCó <b>{hot_count}</b> sản phẩm đang được đề xuất. Chạm vào sản phẩm để xem chi tiết.",
        "en": "🔥 <b>Featured products</b>\n\n<b>{hot_count}</b> products are featured. Tap one to view details.",
        "zh": "🔥 <b>精选商品</b>\n\n当前有 <b>{hot_count}</b> 个精选商品，点击查看详情。",
    },
    "orders": {
        "vi": "📦 <b>Đơn hàng</b>\n\nHiển thị <b>{order_count}</b> đơn hàng gần nhất. Chạm vào một đơn để xem chi tiết.",
        "en": "📦 <b>Your orders</b>\n\nShowing your latest <b>{order_count}</b> orders. Tap one to view details.",
        "zh": "📦 <b>我的订单</b>\n\n显示最近 <b>{order_count}</b> 个订单，点击可查看详情。",
    },
    "nap": {
        "vi": "💳 <b>Nạp tiền</b>\n\nDùng <code>/nap SỐ_TIỀN</code>\nVí dụ: <code>/nap 100000</code>\n\nBot sẽ tạo mã QR cùng nội dung chuyển khoản riêng cho giao dịch.\n\n<blockquote>🏦 {bank_id}\n💳 <code>{bank_account}</code>\n👤 {bank_account_name}</blockquote>",
        "en": "💳 <b>Top up</b>\n\nUse <code>/nap AMOUNT</code>\nExample: <code>/nap 100000</code>\n\nThe bot will generate a QR code and unique transfer content.\n\n<blockquote>🏦 {bank_id}\n💳 <code>{bank_account}</code>\n👤 {bank_account_name}</blockquote>",
        "zh": "💳 <b>充值</b>\n\n使用 <code>/nap 金额</code>\n例如：<code>/nap 100000</code>\n\n机器人会生成二维码和专属转账备注。\n\n<blockquote>🏦 {bank_id}\n💳 <code>{bank_account}</code>\n👤 {bank_account_name}</blockquote>",
    },
    "help": {
        "vi": "❓ <b>Hướng dẫn sử dụng</b>\n\n• <b>Mua nhanh</b> — xem sản phẩm nổi bật\n• <b>Sản phẩm</b> — xem danh sách theo thương hiệu\n• <code>/nap 100000</code> — tạo QR nạp tiền\n• <b>Đơn hàng</b> — xem lịch sử mua\n• <b>Hỗ trợ</b> — liên hệ khi cần trợ giúp\n\n<blockquote>/start · /hot · /products · /nap · /orders · /help · /support · /id · /cancel</blockquote>",
        "en": "❓ <b>Guide</b>\n\n• <b>Quick buy</b> — view featured products\n• <b>Products</b> — browse by brand\n• <code>/nap 100000</code> — create a top-up QR\n• <b>Orders</b> — view purchase history\n• <b>Support</b> — contact support\n\n<blockquote>/start · /hot · /products · /nap · /orders · /help · /support · /id · /cancel</blockquote>",
        "zh": "❓ <b>使用指南</b>\n\n• <b>快速购买</b> — 查看精选商品\n• <b>商品列表</b> — 按品牌浏览\n• <code>/nap 100000</code> — 生成充值二维码\n• <b>我的订单</b> — 查看购买记录\n• <b>客服</b> — 获取帮助\n\n<blockquote>/start · /hot · /products · /nap · /orders · /help · /support · /id · /cancel</blockquote>",
    },
    "support": {
        "vi": "💬 <b>Hỗ trợ</b>\n\nLiên hệ: {support_username}",
        "en": "💬 <b>Support</b>\n\nContact: {support_username}",
        "zh": "💬 <b>客服</b>\n\n联系：{support_username}",
    },
    "id": {
        "vi": "🆔 Telegram ID của bạn: <code>{telegram_id}</code>",
        "en": "🆔 Your Telegram ID: <code>{telegram_id}</code>",
        "zh": "🆔 你的 Telegram ID：<code>{telegram_id}</code>",
    },
}

CONTENT_LABELS = {
    "start": "/start · Trang chủ",
    "products": "/products · Danh sách sản phẩm",
    "hot": "/hot · Sản phẩm nổi bật",
    "nap": "/nap · Nạp tiền",
    "orders": "/orders · Đơn hàng",
    "help": "/help · Hướng dẫn",
    "support": "/support · Hỗ trợ",
    "id": "/id · Telegram ID",
}

AVAILABLE_VARIABLES = {
    "start": ["user_name", "telegram_id", "username", "balance", "support_username", "group_noti", "group_url"],
    "products": ["category_count"],
    "hot": ["hot_count"],
    "nap": ["bank_id", "bank_account", "bank_account_name"],
    "orders": ["order_count"],
    "help": ["group_noti", "group_url"],
    "support": ["support_username"],
    "id": ["telegram_id"],
}


def _telegram_destination_html(value: str) -> str:
    """Chuẩn hóa @username hoặc link t.me thành link HTML an toàn, dễ bấm."""
    raw = str(value or "").strip()
    if not raw:
        return "-"

    username = ""
    lowered = raw.lower()
    if raw.startswith("@"):
        username = raw[1:].strip().strip("/")
    elif lowered.startswith("https://t.me/") or lowered.startswith("http://t.me/"):
        username = raw.split("t.me/", 1)[1].split("?", 1)[0].strip().strip("/")

    if username and all(ch.isalnum() or ch == "_" for ch in username):
        safe_user = escape(username)
        return f'<a href="https://t.me/{safe_user}">@{safe_user}</a>'

    return escape(raw)


def _community_values() -> dict[str, str]:
    # Dùng getattr để content renderer không làm toàn bộ command crash nếu
    # một bản config cũ chưa có field community link.
    group_noti = getattr(settings, "group_noti", "")
    group_url = getattr(settings, "group_url", "")
    return {
        "group_noti": _telegram_destination_html(group_noti),
        "group_url": _telegram_destination_html(group_url),
    }


def _append_missing_community_links(key: str, lang: str, template: str, rendered: str) -> str:
    """Đảm bảo /start và /help cũ trong DB vẫn hiện link mới mà không cần reset content."""
    if key not in {"start", "help"}:
        return rendered

    values = _community_values()
    group_noti = getattr(settings, "group_noti", "")
    group_url = getattr(settings, "group_url", "")
    missing_noti = bool(group_noti) and "{group_noti}" not in template
    missing_group = bool(group_url) and "{group_url}" not in template
    if not (missing_noti or missing_group):
        return rendered

    if lang == "en":
        labels = ("📢 <b>Announcement Channel:</b>", "👥 <b>Community Group:</b>")
    elif lang == "zh":
        labels = ("📢 <b>通知频道：</b>", "👥 <b>社区群组：</b>")
    else:
        labels = ("📢 <b>Kênh Thông Báo:</b>", "👥 <b>Group Cộng Đồng:</b>")

    lines: list[str] = []
    if missing_noti:
        lines.append(f"{labels[0]} {values['group_noti']}")
    if missing_group:
        lines.append(f"{labels[1]} {values['group_url']}")
    block = "\n".join(lines)

    # Với /help, chèn khối cộng đồng trước danh sách command để bố cục tự nhiên.
    if key == "help" and "<blockquote>" in rendered:
        head, tail = rendered.rsplit("<blockquote>", 1)
        return head.rstrip() + "\n\n" + block + "\n\n<blockquote>" + tail

    return rendered.rstrip() + "\n\n" + block


class SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def default_content(key: str, lang: str) -> str:
    lang = normalize_language(lang)
    return DEFAULT_CONTENT.get(key, {}).get(lang) or DEFAULT_CONTENT.get(key, {}).get("vi", "")


def render_content(key: str, lang: str, **variables: Any) -> str:
    lang = normalize_language(lang)
    row = get_bot_content(key, lang)

    # Một template đã lưu nhưng bị để trống không được phép làm command
    # trả về chuỗi rỗng. Luôn quay về nội dung mặc định trong trường hợp này.
    if row and row.get("enabled", 1):
        saved = row.get("content")
        template = str(saved) if saved is not None else ""
        if not template.strip():
            template = default_content(key, lang)
    else:
        template = default_content(key, lang)

    merged_variables = _community_values()
    merged_variables.update({name: str(value) for name, value in variables.items()})
    safe_values = SafeFormatDict(merged_variables)
    try:
        rendered = template.format_map(safe_values)
    except Exception:
        template = default_content(key, lang)
        rendered = template.format_map(safe_values)

    # Lớp bảo vệ cuối: không gửi text rỗng lên Telegram.
    if not str(rendered).strip():
        template = default_content(key, lang)
        rendered = template.format_map(safe_values)

    return _append_missing_community_links(key, lang, template, rendered)
