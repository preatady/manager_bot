from __future__ import annotations

from typing import Any

from app.database import get_bot_content
from app.i18n import normalize_language
from app.utils import escape_html


DEFAULT_CONTENT: dict[str, dict[str, str]] = {
    "start": {
        "vi": "👋 <b>Xin chào {user_name}</b>\n\n💳 Số dư: <b>{balance}</b>\n🆔 ID: <code>{telegram_id}</code>\n\nChọn thao tác bên dưới để bắt đầu.\n💬 Hỗ trợ: {support_username}",
        "en": "👋 <b>Hello {user_name}</b>\n\n💳 Balance: <b>{balance}</b>\n🆔 ID: <code>{telegram_id}</code>\n\nChoose an action below to get started.\n💬 Support: {support_username}",
        "zh": "👋 <b>你好 {user_name}</b>\n\n💳 余额：<b>{balance}</b>\n🆔 ID：<code>{telegram_id}</code>\n\n请选择下方操作开始。\n💬 客服：{support_username}",
    },
    "products": {
        "vi": "🛍 <b>Sản phẩm</b>\n\nCó <b>{category_count}</b> hãng đang khả dụng. Chọn hãng bạn cần bên dưới 👇",
        "en": "🛍 <b>Products</b>\n\n<b>{category_count}</b> brands available. Choose one below 👇",
        "zh": "🛍 <b>商品</b>\n\n当前有 <b>{category_count}</b> 个品牌，请在下方选择 👇",
    },
    "hot": {
        "vi": "🔥 <b>Sản phẩm nổi bật</b>\n\nCó <b>{hot_count}</b> sản phẩm đang được đề xuất. Chạm vào sản phẩm để xem chi tiết.",
        "en": "🔥 <b>Featured products</b>\n\n<b>{hot_count}</b> recommended products. Tap one to view details.",
        "zh": "🔥 <b>精选商品</b>\n\n当前有 <b>{hot_count}</b> 个推荐商品，点击查看详情。",
    },
    "orders": {
        "vi": "📦 <b>Đơn hàng</b>\n\n<b>{order_count}</b> đơn gần nhất của bạn. Chạm vào một đơn để xem chi tiết.",
        "en": "📦 <b>YOUR ORDERS</b>\n\nShowing your latest <b>{order_count}</b> orders. Tap one to view details.",
        "zh": "📦 <b>我的订单</b>\n\n显示最近 <b>{order_count}</b> 个订单，点击可查看详情。",
    },
    "nap": {
        "vi": "💳 <b>Nạp tiền</b>\n\nGõ <code>/nap SỐ_TIỀN</code> — ví dụ <code>/nap 100000</code>.\nBot sẽ tạo QR và mã chuyển khoản riêng.\n\n<blockquote>🏦 {bank_id}\n💳 <code>{bank_account}</code>\n👤 {bank_account_name}</blockquote>",
        "en": "💳 <b>TOP UP VND</b>\n\nUse: <code>/nap AMOUNT</code>\nExample: <code>/nap 100000</code>\n\nThe bot will generate a QR code and unique transfer content.\n\n🏦 Bank: <b>{bank_id}</b>\n💳 Account: <code>{bank_account}</code>\n👤 Account name: <b>{bank_account_name}</b>",
        "zh": "💳 <b>充值 VND</b>\n\n使用：<code>/nap 金额</code>\n例如：<code>/nap 100000</code>\n\n机器人会生成二维码和专属转账备注。\n\n🏦 银行：<b>{bank_id}</b>\n💳 账号：<code>{bank_account}</code>\n👤 户名：<b>{bank_account_name}</b>",
    },
    "help": {
        "vi": "❓ <b>Hướng dẫn nhanh</b>\n\n• <b>Mua nhanh</b> — sản phẩm nổi bật\n• <b>Sản phẩm</b> — xem theo hãng\n• <code>/nap 100000</code> — tạo QR nạp tiền\n• <b>Đơn hàng</b> — xem lịch sử mua\n\n<blockquote>/start · /hot · /products · /nap · /orders · /help</blockquote>",
        "en": "❓ <b>GUIDE</b>\n\n1. Use <b>Quick buy</b> for featured products.\n2. Use <b>Products</b> to browse by brand.\n3. Use <code>/nap 100000</code> to create a VND top-up QR.\n4. Open a product and tap <b>Buy now</b>.\n5. Review purchased items in <b>Orders</b>.\n\n<b>Commands:</b>\n/start · /hot · /products · /nap · /orders · /help",
        "zh": "❓ <b>使用指南</b>\n\n1. 使用 <b>快速购买</b> 查看热门商品。\n2. 使用 <b>商品列表</b> 按品牌浏览。\n3. 使用 <code>/nap 100000</code> 生成充值二维码。\n4. 打开商品并点击 <b>立即购买</b>。\n5. 在 <b>我的订单</b> 中查看已购买商品。\n\n<b>命令：</b>\n/start · /hot · /products · /nap · /orders · /help",
    },
    "support": {
        "vi": "💬 <b>Hỗ trợ</b>\n\nLiên hệ trực tiếp: {support_username}",
        "en": "💬 <b>SUPPORT</b>\n\nContact: {support_username}",
        "zh": "💬 <b>客服</b>\n\n联系：{support_username}",
    },
    "id": {
        "vi": "🆔 Telegram ID: <code>{telegram_id}</code>",
        "en": "🆔 Telegram ID: <code>{telegram_id}</code>",
        "zh": "🆔 Telegram ID：<code>{telegram_id}</code>",
    },
}

CONTENT_LABELS = {
    "start": "/start · Trang chủ",
    "products": "/product(s) · Danh sách hãng",
    "hot": "/hot · Sản phẩm hot",
    "nap": "/nap · Hướng dẫn nạp",
    "orders": "/orders · Đơn hàng",
    "help": "/help · Hướng dẫn",
    "support": "/support · Hỗ trợ",
    "id": "/id · Telegram ID",
}

AVAILABLE_VARIABLES = {
    "start": ["user_name", "telegram_id", "username", "balance", "support_username"],
    "products": ["category_count"],
    "hot": ["hot_count"],
    "nap": ["bank_id", "bank_account", "bank_account_name"],
    "orders": ["order_count"],
    "help": [],
    "support": ["support_username"],
    "id": ["telegram_id"],
}


class SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def default_content(key: str, lang: str) -> str:
    lang = normalize_language(lang)
    return DEFAULT_CONTENT.get(key, {}).get(lang) or DEFAULT_CONTENT.get(key, {}).get("vi", "")


def render_content(key: str, lang: str, **variables: Any) -> str:
    lang = normalize_language(lang)
    row = get_bot_content(key, lang)
    template = str(row.get("content")) if row and row.get("enabled", 1) else default_content(key, lang)
    safe_values = SafeFormatDict({name: str(value) for name, value in variables.items()})
    try:
        return template.format_map(safe_values)
    except Exception:
        return default_content(key, lang).format_map(safe_values)
