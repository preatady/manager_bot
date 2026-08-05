from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.config import settings
from app.database import get_brand_icon_map
from app.emoji_runtime import custom_emoji_allowed
from app.i18n import normalize_language
from app.services.order_service import calculate_total
from app.services.content_service import render_content
from app.utils import canonical_brand_slug, escape_html, format_vnd


STATUS_LABELS = {
    "vi": {"pending":"🕐 Chờ xử lý","purchasing":"🔄 Đang mua","processing":"🕐 Đang xử lý","completed":"✅ Hoàn tất","failed":"❌ Thất bại / đã hoàn tiền","refunded":"↩️ Đã hoàn tiền"},
    "en": {"pending":"🕐 Pending","purchasing":"🔄 Purchasing","processing":"🕐 Processing","completed":"✅ Completed","failed":"❌ Failed / refunded","refunded":"↩️ Refunded"},
    "zh": {"pending":"🕐 待处理","purchasing":"🔄 购买中","processing":"🕐 处理中","completed":"✅ 已完成","failed":"❌ 失败 / 已退款","refunded":"↩️ 已退款"},
}


def _brand_title_icon(product: dict[str, Any]) -> str:
    """Render đúng logo configured app-icon packs trong message HTML nếu brand đã map.

    Telegram custom emoji trong body phải đi qua thẻ <tg-emoji>. Với brand
    chưa xác định chắc chắn, giữ emoji fallback sẵn có thay vì gắn nhầm logo.
    """
    slug = canonical_brand_slug(str(product.get("brand_slug") or ""))
    custom_id = str(get_brand_icon_map().get(slug) or "").strip() if slug else ""
    fallback = str(product.get("brand_icon") or product.get("category_icon") or "📦")
    if custom_id and custom_emoji_allowed():
        return f'<tg-emoji emoji-id="{escape_html(custom_id)}">{escape_html(fallback)}</tg-emoji>'
    return escape_html(fallback)


def _clean_public_description(value: Any) -> str:
    """Làm sạch mô tả hiển thị cho khách mà không đổi ý nghĩa sản phẩm.

    - Ẩn metadata nhà cung cấp nếu upstream chèn vào mô tả.
    - Sửa một số lỗi gõ rõ ràng thường gặp như "linh nhận" -> "Link nhận".
    - Chuẩn hóa mũi tên và khoảng trắng để nội dung dễ đọc hơn.
    """
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""

    kept: list[str] = []
    source_line = re.compile(
        r"^(?:nguồn|source|provider|nhà\s*cung\s*cấp)\b.*$",
        re.IGNORECASE,
    )
    for line in text.split("\n"):
        probe = re.sub(r"^[\s•\-–—🏪🏬📦🔗]+", "", line).strip()
        if source_line.match(probe):
            continue
        kept.append(line.rstrip())
    text = "\n".join(kept)

    # Chỉ sửa "linh" khi ngữ cảnh cho thấy đây rõ ràng là lỗi gõ của "link".
    text = re.sub(
        r"\blinh(?=\s+(?:nhận|kích\s*hoạt|gia\s*hạn|đăng\s*ký|mua|vào|gói|tài\s*khoản|sản\s*phẩm))",
        "Link",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\blinh\s*:", "Link:", text, flags=re.IGNORECASE)
    text = re.sub(r"\blink\s*:", "Link:", text, flags=re.IGNORECASE)
    text = re.sub(r"\bgmail\b", "Gmail", text, flags=re.IGNORECASE)
    text = re.sub(r"\bvpn\b", "VPN", text, flags=re.IGNORECASE)
    text = re.sub(r"\blogin\b", "đăng nhập", text, flags=re.IGNORECASE)
    text = text.replace("->", "→")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_public_error(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)\bDataMmo\b", "hệ thống", text)
    text = re.sub(r"(?i)\btaikhoan\.app\b", "hệ thống", text)
    text = re.sub(r"(?i)\bPartner API\b", "hệ thống", text)
    text = re.sub(r"(?i)\bprovider\b", "hệ thống", text)
    text = re.sub(r"(?i)\bsource\b", "hệ thống", text)
    text = re.sub(r"(?i)giá nguồn", "giá nhập", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def user_home_text(user: dict[str, Any], lang: str = "vi") -> str:
    lang = normalize_language(lang)
    username = f"@{escape_html(user.get('username'))}" if user.get('username') else ("Chưa đặt username" if lang == "vi" else "No username" if lang == "en" else "未设置用户名")
    support = f"@{escape_html(settings.support_username.lstrip('@'))}" if settings.support_username else "-"
    return render_content(
        "start", lang,
        user_name=escape_html(user.get("full_name")),
        telegram_id=user.get("telegram_id"),
        username=username,
        balance=format_vnd(user.get("balance_vnd")),
        support_username=support,
    )


LOW_STOCK_THRESHOLD = 10


def _stock_badge(stock: int, lang: str = "vi") -> str:
    """Ba trạng thái tồn kho thống nhất trên danh sách và trang chi tiết.

    Ngưỡng sắp hết giữ ở 10 sản phẩm để không thay đổi logic tồn kho trước đó.
    """
    lang = normalize_language(lang)
    stock = max(0, int(stock or 0))
    if stock <= 0:
        return "❌ Hết hàng" if lang == "vi" else "❌ Out of stock" if lang == "en" else "❌ 已售罄"
    if stock <= LOW_STOCK_THRESHOLD:
        return "🟡 Sắp hết" if lang == "vi" else "🟡 Low stock" if lang == "en" else "🟡 库存不多"
    return "🟢 Còn hàng" if lang == "vi" else "🟢 In stock" if lang == "en" else "🟢 有货"


def _stock_summary(stock: int, lang: str = "vi") -> str:
    """Dòng tồn kho giữ đủ số lượng và thêm trạng thái màu dễ quét."""
    lang = normalize_language(lang)
    stock = max(0, int(stock or 0))
    if lang == "en":
        return f"Stock {stock} · {_stock_badge(stock, lang)}"
    if lang == "zh":
        return f"库存 {stock} · {_stock_badge(stock, lang)}"
    return f"Còn {stock} · {_stock_badge(stock, lang)}"


PRODUCT_LIST_NAME_LIMIT = 42


def _extract_warranty_suffix(value: str) -> tuple[str, str]:
    """Tách bảo hành khỏi tên để rút gọn mà không làm mất thông tin quan trọng."""
    text = value.strip()

    patterns: tuple[tuple[str, Any], ...] = (
        (
            r"\s*-\s*BẢO\s*HÀNH\s*LOGIN\s*LẦN\s*ĐẦU\s*(\d+)\s*NGÀY\s*$",
            lambda match: f"BH LOGIN {match.group(1)}D",
        ),
        (
            r"\s*-\s*BH\s*LÊN\s*TỚI\s*(\d+)\s*THÁNG\s*$",
            lambda match: f"BH {match.group(1)} THÁNG",
        ),
        (
            r"\s*-\s*BH\s*Ở\s*MÔ\s*TẢ\s*$",
            lambda _match: "BH MÔ TẢ",
        ),
        (
            r"\s*-\s*BH\s*GÓI.*$",
            lambda _match: "BH GÓI",
        ),
        (
            r"\s*-\s*(KBH|BHF)\s*(\d+)D\s*$",
            lambda match: f"{match.group(1).upper()} {match.group(2)}D",
        ),
        (
            r"\s*-\s*(KBH|BHF)\s*$",
            lambda match: match.group(1).upper(),
        ),
        (
            r"\s*-\s*BH\s*(\d+)\s*(DAY|D|NGÀY|H|THÁNG)\s*$",
            lambda match: (
                f"BH {match.group(1)}D"
                if match.group(2).upper() in {"DAY", "D", "NGÀY"}
                else f"BH {match.group(1)}H"
                if match.group(2).upper() == "H"
                else f"BH {match.group(1)} THÁNG"
            ),
        ),
        (
            r"\s*-\s*BH\s*(\d+)\s*$",
            lambda match: f"BH {match.group(1)}D",
        ),
    )

    for pattern, formatter in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return text[: match.start()].strip(), str(formatter(match))
    return text, ""


def _append_product_tag(tags: list[str], tag: str) -> None:
    if tag and tag not in tags:
        tags.append(tag)


def _smart_product_name(value: Any, limit: int = PRODUCT_LIST_NAME_LIMIT) -> str:
    """Tạo tên bán hàng ngắn, đồng nhất nhưng vẫn giữ đúng thông tin cốt lõi.

    Ví dụ tên API rất dài:
    ``CHAT GPT PLUS 1 THÁNG TRIAL 100% PAY APPLE PAY, ... - BH 1D``
    được trình bày thành:
    ``GPT PLUS 1 THÁNG TRIAL [APPLEPAY] - BH 1D``.

    Chỉ thay tên tại danh sách Hot/danh mục. Trang chi tiết vẫn dùng nguyên văn
    tên API, vì vậy khách không bị mất thông tin khi mở sản phẩm.
    """
    text = unicodedata.normalize("NFC", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "SẢN PHẨM"

    base, warranty = _extract_warranty_suffix(text)
    tags: list[str] = []

    # Chuyển các thuộc tính quan trọng thành tag dễ quét, thay vì giữ câu dài.
    tagged_patterns: tuple[tuple[str, str], ...] = (
        (r"\b(?:100%\s*)?(?:PAY\s*)?APPLE\s*PAY\b", "[APPLEPAY]"),
        (r"\(?\s*HÀNG\s+INAPP\s*\)?", "[INAPP]"),
        (r"\bHÀNG\s+MAIL\s+ICLOUD/GMAIL\b", "[ICLOUD/GMAIL]"),
        (r"\bHÀNG\s+MAIL\s+ICLOUD/HOTMAIL\b", "[ICLOUD/HOTMAIL]"),
        (r"\bMAIL\s+ICLOUD/GMAIL\b", "[ICLOUD/GMAIL]"),
        (r"\bMAIL\s+ICLOUD/HOTMAIL\b", "[ICLOUD/HOTMAIL]"),
        (r"\bMAIL\s+ICLOUD\b", "[ICLOUD]"),
        (r"\bHÀNG\s+TRICK\b", "[TRICK]"),
        (r"\bDẠNG\s+JSON\b", "[JSON]"),
        (r"\bCHPLAY\b", "[CHPLAY]"),
    )
    for pattern, tag in tagged_patterns:
        if re.search(pattern, base, flags=re.IGNORECASE):
            _append_product_tag(tags, tag)
            base = re.sub(pattern, " ", base, flags=re.IGNORECASE)

    if "[APPLEPAY]" in tags:
        base = re.sub(r"(?<!\w)100%(?!\w)", " ", base, flags=re.IGNORECASE)

    # Một số nguồn chỉ ghi phần mail mà không có tiền tố "hàng mail".
    bare_mail_patterns: tuple[tuple[str, str], ...] = (
        (r"\b(?:PAY\s+)?ICLOUD/GMAIL\b", "[ICLOUD/GMAIL]"),
        (r"\b(?:PAY\s+)?ICLOUD/HOTMAIL\b", "[ICLOUD/HOTMAIL]"),
    )
    for pattern, tag in bare_mail_patterns:
        if re.search(pattern, base, flags=re.IGNORECASE):
            _append_product_tag(tags, tag)
            base = re.sub(pattern, " ", base, flags=re.IGNORECASE)

    # "Inapp Hotmail" là một biến thể cụ thể; gộp thành một tag ngắn.
    if re.search(r"\bINAPP\s+HOTMAIL\b", base, flags=re.IGNORECASE):
        _append_product_tag(tags, "[INAPP-HOTMAIL]")
        base = re.sub(r"\bINAPP\s+HOTMAIL\b", " ", base, flags=re.IGNORECASE)
    elif re.search(r"\bINAPP\b", base, flags=re.IGNORECASE):
        _append_product_tag(tags, "[INAPP]")
        base = re.sub(r"\bINAPP\b", " ", base, flags=re.IGNORECASE)

    replacements: tuple[tuple[str, str], ...] = (
        (r"\bCHAT\s*GPT\b", "GPT"),
        (r"\bZOOM\s+ZOOM\b", "ZOOM"),
        (r"\bOPEN\s+ART\b", "OPENART"),
        (r"\bVEO3\b", "VEO 3"),
        (r"\b1TH\b", "1 THÁNG"),
        (r"\b(\d+)\s*DAY\b", r"\1D"),
        (r"\bACCOUNT\b", ""),
        (r"\bTÀI\s+KHOẢN\b", ""),
        (r"\bNÂNG\s+ĐƯỢC\s+CHÍNH\s+CHỦ\b", ""),
        (r"\bNÂNG\s+CẤP\s+CHÍNH\s+CHỦ\b", ""),
        (r"\bCẤP\s+SẴN\b", ""),
        (r"\bFULL\s+BẢO\s+HÀNH\b", ""),
        (r"\bTỶ\s+LỆ\s+DIE\s+RẤT\s+THẤP\s*\(<2%\)", ""),
        (r"\bTỶ\s+LỆ\s+TRIAL\s+CAO\b", "TRIAL CAO"),
        (r"\bSIÊU\s+TRÂU\b", ""),
        (r"\bIDEAL\s+TRÂU\s+BÒ\b", "IDEAL"),
        (r"\bĐỌC\s+MÔ\s+TẢ\b", ""),
        (r"\bCÓ\s+HD\s+LOGIN\b", "HD LOGIN"),
        (r"\bREG\s+SẴN\s+BẰNG\s+@?GMAIL\b", "GMAIL"),
        (r"\bKÈM\s+MAIL\s+GỐC\b", "MAIL GỐC"),
        (r"\bCÓ\s+THỂ\s+BYBASS\b", "BYPASS"),
        (r"\bBYBASS\b", "BYPASS"),
        (r"\bDÙNG\s+ADD\s+9ROUTER\b", "9ROUTER"),
        (r"\bBYPASS\s+PHONE\b", "BYPASS"),
        (r"\bCÓ\s+THỂ\s+DÙNG\s+ĐƯỢC\b", ""),
        (r"\bHẠN\s+LÊN\s+ĐẾN\b", ""),
        (r"\bHÀNG\s+GMAIL\b", "GMAIL"),
        (r"\bCÓ\s+(\d+[Kk]?)\s+CREDITS?\b", r"\1 CREDITS"),
        (r"\bCRE\b", "CREDITS"),
        (r"\bCREDIT\b", "CREDITS"),
        (r"\bPROMO\b", ""),
        (r"\bKEY\s+RETAIL\s+KEY\s+WINDOWS\b", "WINDOWS KEY"),
        (r"\bPROV\.V\b", "PRO"),
        (r"\bV\.V\b", ""),
        (r"\bLINH\s*-\s*", ""),
    )
    for pattern, replacement in replacements:
        base = re.sub(pattern, replacement, base, flags=re.IGNORECASE)

    # Giữ thời hạn ở tên ChatGPT GO, chỉ bỏ đúng từ "date" và "random".
    base = re.sub(
        r"\bDATE\s+(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?\s*TH[ÁA]NG)\b",
        r"\1",
        base,
        flags=re.IGNORECASE,
    )
    base = re.sub(r"\bDATE\s+[0-9/]+(?:-[0-9/]+)?", "", base, flags=re.IGNORECASE)
    base = re.sub(r"\bRANDOM\b", "", base, flags=re.IGNORECASE)

    # Các câu marketing sau dấu phẩy không cần xuất hiện ở danh sách.
    base = re.sub(r",.*$", "", base)
    base = re.sub(
        r"\bMINIMAX\s+M3\s+VỚI\s+KIMI\s+2\.7\b",
        "MINIMAX M3 + KIMI 2.7",
        base,
        flags=re.IGNORECASE,
    )
    base = re.sub(r"\bSAME\s+VỚI\s+SONNET\s+[\d.]+.*$", "", base, flags=re.IGNORECASE)

    # Warranty đôi khi bị lặp trong phần tên trước khi lại xuất hiện ở suffix.
    base = re.sub(r"\b(?:KBH|BHF)\b", "", base, flags=re.IGNORECASE)
    base = re.sub(r"\s*[/|]\s*", "/", base)
    base = re.sub(r"\s{2,}", " ", base).strip(" -(),")

    # Các trường hợp dài nhưng có cách gọi ngắn, rõ hơn và không mất ý nghĩa.
    base = re.sub(r"\bCDK\s+CODE\s+GPT\s+PLUS(?:\s+CÁ\s+NHÂN)?\b", "GPT PLUS CDK", base, flags=re.IGNORECASE)
    base = re.sub(r"\bSUPER\s+GROK\b", "GROK SUPER", base, flags=re.IGNORECASE)
    base = re.sub(r"\bLOGIN\s+EMAIL\b", "[EMAIL]", base, flags=re.IGNORECASE)
    base = re.sub(r"\bTHẺ\s+VIỆT\s+GMAIL\b", "[THẺ VIỆT]", base, flags=re.IGNORECASE)

    display = base.upper()
    if tags:
        display = f"{display} {' '.join(tags)}".strip()
    if warranty:
        display = f"{display} - {warranty.upper()}".strip()
    display = re.sub(r"\s{2,}", " ", display).strip(" -")

    # Chỉ khi vẫn vượt giới hạn mới dùng viết tắt có kiểm soát.
    if len(display) > limit:
        compact_rules: tuple[tuple[str, str], ...] = (
            (r"\bCÁ NHÂN\b", ""),
            (r"\bMICROSOFT\b", "MS"),
            (r"\bTHIẾT BỊ\b", "TB"),
            (r"\bCREDITS\b", "CRE"),
            (r"\bPREMIUM\b", "PREM"),
            (r"\bPHONE\b", ""),
        )
        for pattern, replacement in compact_rules:
            display = re.sub(pattern, replacement, display, flags=re.IGNORECASE)
            display = re.sub(r"\s{2,}", " ", display).strip(" -")
            if len(display) <= limit:
                break

    # Cực hiếm: cắt ở ranh giới từ, nhưng luôn giữ suffix bảo hành.
    if len(display) > limit:
        warranty_match = re.search(r"\s+-\s+(?:BH|BHF|KBH).*$", display)
        suffix = display[warranty_match.start():] if warranty_match else ""
        body = display[: warranty_match.start()].strip() if warranty_match else display
        available = max(16, limit - len(suffix) - 1)
        clipped = body[:available].rstrip()
        if len(body) > available and " " in clipped:
            clipped = clipped.rsplit(" ", 1)[0]
        display = f"{clipped.rstrip(' -/')}…{suffix}" if len(body) > len(clipped) else f"{clipped}{suffix}"

    return display


def _list_product_name(product: dict[str, Any]) -> str:
    return _smart_product_name(product.get("name"), PRODUCT_LIST_NAME_LIMIT)


def _product_summary(product: dict[str, Any], index: int, lang: str = "vi") -> str:
    """Card 2 dòng có ký tự biên ┃ cố định trên mọi Telegram client.

    Tên sản phẩm được giữ nguyên theo API. Ký tự ┃ được chèn trực tiếp thay vì
    phụ thuộc vào cách Telegram render <blockquote>, nên giao diện luôn có ranh
    giới rõ trên cả điện thoại lẫn desktop.
    """
    stock = max(0, int(product.get("stock") or 0))
    icon = _brand_title_icon(product)
    name = escape_html(_list_product_name(product))
    price = format_vnd(product.get("sale_price_vnd"))

    if stock <= 0:
        # Dấu X nhận diện nhanh; toàn bộ phần thông tin bị gạch khi đã hết hàng.
        return (
            f"┃ <b>{index:02d}</b>  ❌ {icon} <s><b>{name}</b></s>\n"
            f"┃ <s><b>{price}</b>  ·  Còn 0  ·  Hết hàng</s>"
        )

    stock_text = _stock_summary(stock, lang)
    return (
        f"┃ <b>{index:02d}</b>  {icon} <b>{name}</b>\n"
        f"┃ <b>{price}</b>  ·  {stock_text}"
    )

def hot_header_text(
    count: int,
    lang: str = "vi",
    products: list[dict[str, Any]] | None = None,
    *,
    page: int = 0,
    page_size: int = 4,
) -> str:
    """Danh sách Hot tối giản, 4 card/trang để vừa một màn hình mobile."""
    lang = normalize_language(lang)
    products = list(products or [])
    page_size = max(1, int(page_size))
    total = max(int(count or 0), len(products))
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(int(page), total_pages - 1))
    current = products[page * page_size:page * page_size + page_size]

    if lang == "en":
        lines = [
            "🔥 <b>FEATURED PRODUCTS</b>",
            f"<i>{total} picks · Page {page + 1}/{total_pages} · Tap a number to view</i>",
        ]
    elif lang == "zh":
        lines = [
            "🔥 <b>热门商品</b>",
            f"<i>共 {total} 个推荐 · 第 {page + 1}/{total_pages} 页 · 点击编号查看</i>",
        ]
    else:
        lines = [
            "🔥 <b>SẢN PHẨM NỔI BẬT</b>",
            f"<i>{total} lựa chọn · Trang {page + 1}/{total_pages} · Chạm số để xem</i>",
        ]

    if current:
        start_index = page * page_size + 1
        lines += ["", "\n\n".join(
            _product_summary(item, start_index + offset, lang)
            for offset, item in enumerate(current)
        )]
    elif total <= 0:
        empty = "Chưa có sản phẩm nổi bật." if lang == "vi" else "No featured products yet." if lang == "en" else "暂无热门商品。"
        lines += ["", empty]
    return "\n".join(lines)

def categories_text(lang: str = "vi", category_count: int = 0, product_count: int = 0) -> str:
    lang = normalize_language(lang)
    if lang == "en":
        return (
            "🛍 <b>CHOOSE A BRAND</b>\n"
            f"<blockquote><b>{product_count}</b> products across <b>{category_count}</b> groups. Choose a brand below.</blockquote>"
        )
    if lang == "zh":
        return (
            "🛍 <b>选择品牌</b>\n"
            f"<blockquote>共 <b>{product_count}</b> 个商品，分为 <b>{category_count}</b> 个分类。请选择下方品牌。</blockquote>"
        )
    return (
        "🛍 <b>CHỌN THƯƠNG HIỆU</b>\n"
        f"<blockquote>Có <b>{product_count}</b> sản phẩm trong <b>{category_count}</b> nhóm. Chọn thương hiệu bên dưới.</blockquote>"
    )


def product_list_text(
    category_name: str,
    total: int,
    lang: str = "vi",
    *,
    products: list[dict[str, Any]] | None = None,
    page: int = 0,
    page_size: int = 4,
) -> str:
    """Danh sách theo thương hiệu dùng cùng visual system với màn Hot."""
    lang = normalize_language(lang)
    name = escape_html(category_name)
    products = list(products or [])
    page_size = max(1, int(page_size))
    total_pages = max(1, (max(0, total) + page_size - 1) // page_size)
    page = max(0, min(int(page), total_pages - 1))
    current = products[page * page_size:page * page_size + page_size] if products else []

    if lang == "en":
        lines = [
            f"🛍 <b>{name}</b>",
            f"<i>{total} products · Page {page + 1}/{total_pages} · Tap a number to view</i>",
        ]
    elif lang == "zh":
        lines = [
            f"🛍 <b>{name}</b>",
            f"<i>共 {total} 个商品 · 第 {page + 1}/{total_pages} 页 · 点击编号查看</i>",
        ]
    else:
        lines = [
            f"🛍 <b>{name}</b>",
            f"<i>{total} sản phẩm · Trang {page + 1}/{total_pages} · Chạm số để xem</i>",
        ]

    if current:
        start_index = page * page_size + 1
        lines += ["", "\n\n".join(
            _product_summary(item, start_index + offset, lang)
            for offset, item in enumerate(current)
        )]
    elif total <= 0:
        empty = "Chưa có sản phẩm trong nhóm này." if lang == "vi" else "No products in this group." if lang == "en" else "该分类暂无商品。"
        lines += ["", empty]
    return "\n".join(lines)

def product_detail_text(product: dict[str, Any], quantity: int = 1, lang: str = "vi") -> str:
    """Chi tiết sản phẩm cho khách: gọn, không hiển thị nhà cung cấp."""
    lang = normalize_language(lang)
    quantity = max(1, quantity)
    total = int(product["sale_price_vnd"]) * quantity
    stock_value = int(product.get("stock") or 0)
    # Giữ số lượng là số; trạng thái hết/sắp hết được badge bên cạnh diễn đạt.
    # Tránh trường hợp "Tồn kho: Hết hàng · ⛔ Hết hàng" bị lặp nghĩa.
    stock = str(max(0, stock_value))

    description = _clean_public_description(product.get("description"))
    desc = escape_html(description[:1400]) if description else ""
    icon = _brand_title_icon(product)
    name = escape_html(str(product.get("name") or "Sản phẩm").strip())
    title = f"❌ {icon} <b><s>{name}</s></b>" if stock_value <= 0 else f"{icon} <b>{name}</b>"
    price = format_vnd(product["sale_price_vnd"])
    total_text = format_vnd(total)
    badge = _stock_badge(stock_value, lang)

    if lang == "en":
        lines = [
            title,
            "",
            f"💰 Price: <b>{price}</b>",
            f"📦 Stock: <b>{stock}</b> · {badge}",
            f"➕ Quantity: <b>{quantity}</b>",
        ]
        if quantity > 1:
            lines.append(f"🧾 <b>Total: {total_text}</b>")
        if product.get("requires_email"):
            lines.append("📧 Recipient email required.")
        if product.get("requires_slot_months"):
            lines.append("📆 Price depends on the selected duration.")
        if product.get("manual_input_type"):
            lines.append("⚠️ Additional recipient information is required; automatic purchase is unavailable for this item.")
        if desc:
            lines += ["", f"<blockquote>📝 <b>Information:</b>\n{desc}</blockquote>"]
        return "\n".join(lines)

    if lang == "zh":
        lines = [
            title,
            "",
            f"💰 价格：<b>{price}</b>",
            f"📦 库存：<b>{stock}</b> · {badge}",
            f"➕ 数量：<b>{quantity}</b>",
        ]
        if quantity > 1:
            lines.append(f"🧾 <b>合计：{total_text}</b>")
        if product.get("requires_email"):
            lines.append("📧 需要填写接收邮箱。")
        if product.get("requires_slot_months"):
            lines.append("📆 价格根据选择的时长计算。")
        if product.get("manual_input_type"):
            lines.append("⚠️ 该商品需要额外收件信息，暂不支持自动购买。")
        if desc:
            lines += ["", f"<blockquote>📝 <b>商品信息：</b>\n{desc}</blockquote>"]
        return "\n".join(lines)

    lines = [
        title,
        "",
        f"💰 Giá: <b>{price}</b>",
        f"➕ Số lượng: <b>{quantity}</b>",
        f"📦 Tồn kho: <b>{stock}</b> · {badge}",
    ]
    if quantity > 1:
        lines.append(f"🧾 <b>Tạm tính: {total_text}</b>")
    if product.get("requires_email"):
        lines.append("📧 Cần nhập email để nhận sản phẩm.")
    if product.get("requires_slot_months"):
        lines.append("📆 Giá được tính theo thời hạn đã chọn.")
    if product.get("manual_input_type"):
        lines.append("⚠️ Sản phẩm cần thêm thông tin người nhận và chưa hỗ trợ mua tự động.")
    if desc:
        lines += ["", f"<blockquote>📝 <b>Thông tin:</b>\n{desc}</blockquote>"]
    return "\n".join(lines)


def confirm_order_text(*, user: dict[str, Any], product: dict[str, Any], quantity: int, customer_email: str | None, slot_months: int | None, lang: str = "vi") -> str:
    lang = normalize_language(lang)
    total = calculate_total(product, quantity, slot_months)
    name = escape_html(product["name"])
    product_icon = _brand_title_icon(product)
    balance = format_vnd(user.get("balance_vnd"))
    if lang == "en":
        lines = ["🧾 <b>CONFIRM ORDER</b>", "", f"{product_icon} Product: <b>{name}</b>", f"➕ Quantity: <b>{quantity}</b>"]
        if slot_months:
            lines.append(f"📆 Duration: <b>{slot_months} months</b>")
        if customer_email:
            lines.append(f"📧 Email: <code>{escape_html(customer_email)}</code>")
        lines += [f"💰 Total: <b>{format_vnd(total)}</b>", f"💳 Current balance: <b>{balance}</b>", "", "Tap <b>Confirm purchase</b> to continue."]
        return "\n".join(lines)
    if lang == "zh":
        lines = ["🧾 <b>确认订单</b>", "", f"{product_icon} 商品：<b>{name}</b>", f"➕ 数量：<b>{quantity}</b>"]
        if slot_months:
            lines.append(f"📆 时长：<b>{slot_months} 个月</b>")
        if customer_email:
            lines.append(f"📧 邮箱：<code>{escape_html(customer_email)}</code>")
        lines += [f"💰 合计：<b>{format_vnd(total)}</b>", f"💳 当前余额：<b>{balance}</b>", "", "点击 <b>确认购买</b> 继续。"]
        return "\n".join(lines)
    lines = ["🧾 <b>XÁC NHẬN ĐƠN HÀNG</b>", "", f"{product_icon} Sản phẩm: <b>{name}</b>", f"➕ Số lượng: <b>{quantity}</b>"]
    if slot_months:
        lines.append(f"📆 Thời hạn: <b>{slot_months} tháng</b>")
    if customer_email:
        lines.append(f"📧 Email: <code>{escape_html(customer_email)}</code>")
    lines += [f"💰 Thành tiền: <b>{format_vnd(total)}</b>", f"💳 Số dư hiện tại: <b>{balance}</b>", "", "Bấm <b>Xác nhận mua</b> để tiếp tục."]
    return "\n".join(lines)


def orders_text(count: int, lang: str = "vi") -> str:
    return render_content("orders", lang, order_count=count)


def order_detail_text(order: dict[str, Any], lang: str = "vi") -> str:
    """Chi tiết đơn cho khách; không lộ provider/mã đơn nội bộ của nhà cung cấp."""
    lang = normalize_language(lang)
    status = STATUS_LABELS[lang].get(str(order.get("status")), str(order.get("status")))
    code = escape_html(order.get("order_code"))
    name = escape_html(order.get("product_name"))

    if lang == "en":
        labels = ("ORDER DETAILS", "Order code", "Product", "Quantity", "Total", "Status", "Email")
    elif lang == "zh":
        labels = ("订单详情", "订单号", "商品", "数量", "合计", "状态", "邮箱")
    else:
        labels = ("CHI TIẾT ĐƠN HÀNG", "Mã đơn", "Sản phẩm", "Số lượng", "Thành tiền", "Trạng thái", "Email")

    lines = [
        f"🧾 <b>{labels[0]}</b>",
        "",
        f"• {labels[1]}: <code>{code}</code>",
        f"• {labels[2]}: <b>{name}</b>",
        f"• {labels[3]}: <b>{order.get('quantity')}</b>",
        f"• {labels[4]}: <b>{format_vnd(order.get('total_vnd'))}</b>",
        f"• {labels[5]}: <b>{escape_html(status)}</b>",
    ]
    if order.get("customer_email"):
        lines.append(f"• {labels[6]}: <code>{escape_html(order.get('customer_email'))}</code>")
    if order.get("error_text"):
        public_error = _clean_public_error(order.get("error_text"))
        if public_error:
            lines.extend(["", f"⚠️ {escape_html(public_error)}"])
    if order.get("delivery_text"):
        lines.extend(["", str(order.get("delivery_text"))])
    return "\n".join(lines)
