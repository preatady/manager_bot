from __future__ import annotations

LANGUAGES = {"vi": "Tiếng Việt", "en": "English", "zh": "中文"}

TEXT = {
    "vi": {
        "quick_buy": "🔥 Mua nhanh", "products": "🛍 Xem sản phẩm", "topup": "💳 Nạp tiền", "orders": "📦 Đơn hàng", "help": "❓ Hướng dẫn", "support": "💬 Hỗ trợ",
        "placeholder": "Chọn chức năng...", "hot": "🔥 Sản phẩm hot", "all_products": "🛍 Tất cả sản phẩm", "view_all_brands": "🛍 Xem toàn bộ theo hãng",
        "home": "🏠 Trang chủ", "prev": "⬅ Trước", "next": "Sau ➡", "choose_brand": "🏷 Chọn hãng khác", "buy_now": "🛒 Mua ngay",
        "recipient_required": "⚠️ Sản phẩm cần thông tin người nhận", "cancel": "❌ Hủy", "confirm_buy": "✅ Xác nhận mua", "months": "tháng",
        "stock_out": "❌ Hết", "stock": "📦", "language_title": "🌐 <b>Chọn ngôn ngữ</b>\n\nHãy chọn ngôn ngữ bạn muốn dùng trong bot.", "language_saved": "✅ Đã lưu ngôn ngữ: <b>Tiếng Việt</b>",
        "broadcast_global_title": "📢 <b>Thông báo từ shop</b>", "broadcast_product_title": "🔥 <b>Sản phẩm nổi bật</b>", "broadcast_price": "Giá bán", "broadcast_stock": "Tồn kho", "broadcast_cta": "👉 Mở bot và bấm /start để xem sản phẩm.",
        "unknown": "Mình chưa hiểu yêu cầu này. Hãy chọn một nút trong menu.",
    },
    "en": {
        "quick_buy": "🔥 Quick buy", "products": "🛍 Products", "topup": "💳 Top up", "orders": "📦 Orders", "help": "❓ Guide", "support": "💬 Support",
        "placeholder": "Choose an action...", "hot": "🔥 Hot products", "all_products": "🛍 All products", "view_all_brands": "🛍 Browse all brands",
        "home": "🏠 Home", "prev": "⬅ Previous", "next": "Next ➡", "choose_brand": "🏷 Other brands", "buy_now": "🛒 Buy now",
        "recipient_required": "⚠️ Recipient information required", "cancel": "❌ Cancel", "confirm_buy": "✅ Confirm purchase", "months": "months",
        "stock_out": "❌ Out", "stock": "📦", "language_title": "🌐 <b>Select language</b>\n\nChoose the language you want to use in this bot.", "language_saved": "✅ Language saved: <b>English</b>",
        "broadcast_global_title": "📢 <b>Store announcement</b>", "broadcast_product_title": "🔥 <b>Featured product</b>", "broadcast_price": "Price", "broadcast_stock": "Stock", "broadcast_cta": "👉 Open the bot and tap /start to view products.",
        "unknown": "I don't understand that yet. Please choose an option from the menu.",
    },
    "zh": {
        "quick_buy": "🔥 快速购买", "products": "🛍 商品列表", "topup": "💳 充值", "orders": "📦 我的订单", "help": "❓ 使用指南", "support": "💬 客服",
        "placeholder": "请选择功能...", "hot": "🔥 热门商品", "all_products": "🛍 全部商品", "view_all_brands": "🛍 查看全部品牌",
        "home": "🏠 首页", "prev": "⬅ 上一页", "next": "下一页 ➡", "choose_brand": "🏷 选择其他品牌", "buy_now": "🛒 立即购买",
        "recipient_required": "⚠️ 该商品需要收件人信息", "cancel": "❌ 取消", "confirm_buy": "✅ 确认购买", "months": "个月",
        "stock_out": "❌ 售罄", "stock": "📦", "language_title": "🌐 <b>选择语言</b>\n\n请选择你想在机器人中使用的语言。", "language_saved": "✅ 已保存语言：<b>中文</b>",
        "broadcast_global_title": "📢 <b>店铺通知</b>", "broadcast_product_title": "🔥 <b>精选商品</b>", "broadcast_price": "价格", "broadcast_stock": "库存", "broadcast_cta": "👉 打开机器人并发送 /start 查看商品。",
        "unknown": "暂时无法识别该操作，请从菜单中选择功能。",
    },
}


def normalize_language(code: str | None) -> str:
    code = str(code or "vi").strip().lower()
    return code if code in LANGUAGES else "vi"


def t(key: str, lang: str | None = None) -> str:
    lang = normalize_language(lang)
    return TEXT.get(lang, {}).get(key) or TEXT["vi"].get(key) or key


def menu_values(key: str) -> set[str]:
    return {values[key] for values in TEXT.values() if key in values}
