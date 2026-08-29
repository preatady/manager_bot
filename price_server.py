import asyncio
import csv
import hashlib
import html
import hmac
import json
import re
import time
from datetime import datetime, timedelta, timezone
from io import StringIO
from typing import Any
from urllib.parse import quote

import httpx
import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from app.config import settings
from app.database import (
    add_hot_product,
    create_broadcast_log,
    hot_product_id_set,
    initialize_database as initialize_bot_database,
    list_all_users,
    log_broadcast_target,
    process_sepay_payment,
    recent_broadcasts,
    remove_hot_product,
    get_bot_content,
    save_bot_content,
    reset_bot_content,
    get_auto_broadcast_rule,
    list_auto_broadcast_rules,
    save_auto_broadcast_rule,
    update_auto_broadcast_runtime,
    disable_auto_broadcast_rule,
)
from app.i18n import t
from app.services.content_service import CONTENT_LABELS, AVAILABLE_VARIABLES, default_content
from app.services.catalog_service import catalog_service
from app.product_names import set_product_display_name
from app.services.manager_bot_service import manager_bot_service
from app.services.sepay_reconcile import reconcile_sepay_transactions, notify_topup_success
from app.utils import product_token
from app.admin import repository as admin_repo
from app.admin.routes import router as admin_router
from app.admin.security import (
    admin_is_configured,
    initialize_admin_security,
    same_origin_request,
    session_from_request,
)
from pricing import (
    calculate_effective_price,
    get_connection,
    get_effective_price,
    get_manual_price,
    get_product_pricing,
    get_product_pricing_many,
    get_smart_rules,
    get_usd_to_vnd_rate,
    initialize_database,
    save_product_snapshot,
    set_manual_price,
    set_product_pricing,
    set_usd_to_vnd_rate,
)

app = FastAPI(title="Tạp Hóa MMO SmartOps v9")
templates = Jinja2Templates(directory="templates")

initialize_database()
initialize_bot_database()
initialize_admin_security()
admin_repo.initialize_admin_database()

app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(admin_router)


@app.middleware("http")
async def smartops_admin_guard(request: Request, call_next):
    path = request.url.path
    public_paths = {"/login", "/admin/setup", "/health", "/favicon.ico"}
    public_prefixes = ("/static/", "/webhook/")
    if path in public_paths or any(path.startswith(prefix) for prefix in public_prefixes):
        return await call_next(request)

    if not admin_is_configured():
        return RedirectResponse("/admin/setup", status_code=303)

    session = session_from_request(request)
    if not session:
        return RedirectResponse("/login", status_code=303)

    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"} and not same_origin_request(request):
        return JSONResponse(
            {"success": False, "message": "Yêu cầu ghi dữ liệu bị từ chối do không cùng nguồn."},
            status_code=403,
        )

    request.state.admin_session = session
    return await call_next(request)

CATALOG_CACHE_TTL_SECONDS = 180
catalog_cache: dict[str, Any] = {"products": [], "expires_at": 0.0}


@app.middleware("http")
async def smartops_server_timing(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if request.url.path.startswith("/admin"):
        response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
        response.headers["X-SmartOps-Time-Ms"] = f"{elapsed_ms:.1f}"
    return response

MODE_LABELS = {
    "smart_auto": "Smart Auto",
    "fixed_profit": "Lãi cố định",
    "percent": "Lãi phần trăm",
    "manual": "Giá cố định",
    "marketing_999": "Giá marketing .999",
}


def redirect_with_notice(message: str) -> RedirectResponse:
    return RedirectResponse(url=f"/admin/pricing?notice={quote(message)}", status_code=303)


def redirect_with_error(message: str) -> RedirectResponse:
    return RedirectResponse(url=f"/admin/pricing?error={quote(message)}", status_code=303)


def action_response(request: Request, message: str, *, success: bool = True, data: dict[str, Any] | None = None):
    wants_json = (
        request.headers.get("X-Requested-With", "").lower() == "xmlhttprequest"
        or "application/json" in request.headers.get("Accept", "").lower()
    )
    if wants_json:
        payload: dict[str, Any] = {"success": success, "message": message}
        if data:
            payload.update(data)
        return JSONResponse(payload, status_code=200 if success else 400)
    return redirect_with_notice(message) if success else redirect_with_error(message)


def _validate_profit_before_save(product_id: str, pricing_mode: str, value: int | float | None) -> None:
    guard = admin_repo.profit_guard_settings()
    if guard["mode"] != "block":
        return
    product = get_product_pricing(product_id)
    if not product:
        return
    source = int(product.get("source_price_vnd") or 0)
    manual = int(value or 0) if pricing_mode == "manual" else None
    fixed = int(value or 0) if pricing_mode == "fixed_profit" else None
    percent = float(value or 0) if pricing_mode == "percent" else None
    sale = calculate_effective_price(
        source_price_vnd=source,
        pricing_mode=pricing_mode,
        manual_price_vnd=manual,
        fixed_profit_vnd=fixed,
        profit_percent=percent,
    )
    ok, message = admin_repo.validate_profit_guard(source, sale)
    if not ok:
        raise ValueError(message)


def parse_vnd(raw_value: str, *, allow_empty: bool = False) -> int | None:
    cleaned = (
        str(raw_value or "")
        .strip()
        .replace(".", "")
        .replace(",", "")
        .replace(" ", "")
        .replace("đ", "")
        .replace("₫", "")
    )
    if cleaned == "":
        if allow_empty:
            return None
        raise ValueError("Giá trị tiền không được để trống.")
    if not cleaned.isdigit():
        raise ValueError("Giá trị tiền phải là số nguyên dương.")
    return int(cleaned)


def parse_percent(raw_value: str) -> float:
    cleaned = str(raw_value or "").strip().replace(" ", "").replace(",", ".").replace("%", "")
    if cleaned == "":
        raise ValueError("Phần trăm không được để trống.")
    try:
        return float(cleaned)
    except ValueError as exc:
        raise ValueError("Phần trăm không hợp lệ.") from exc


def format_vnd(amount: int | float | None) -> str:
    amount = int(amount or 0)
    return f"{amount:,}".replace(",", ".") + "đ"


async def load_catalog(*, force: bool = False) -> list[dict[str, Any]]:
    current_time = time.monotonic()
    cached_products = catalog_cache["products"]
    expires_at = float(catalog_cache["expires_at"])
    if not force and cached_products and current_time < expires_at:
        return cached_products

    normalized = await catalog_service.get_products(force_refresh=force)
    products: list[dict[str, Any]] = []
    for item in normalized:
        products.append({
            "_id": item["id"],
            "product_name": item["name"],
            "source_price_vnd": item.get("source_vnd", 0),
            "source_price_usd": item.get("source_usd", 0),
            "available": item.get("stock", 0),
            "description": item.get("description", ""),
            "slotProductType": item.get("type", "account"),
            "requiresCustomerEmail": item.get("requires_email", False),
            "provider": item.get("provider", "taikhoan"),
            "provider_label": item.get("provider_label", "taikhoan.app"),
            "external_product_id": item.get("external_product_id"),
            "external_variant_id": item.get("external_variant_id"),
        })

    catalog_cache["products"] = products
    catalog_cache["expires_at"] = current_time + CATALOG_CACHE_TTL_SECONDS
    return products


def _guess_brand_name(product_name: str) -> str:
    name = product_name.lower()
    mapping = [
        ("chatgpt", "ChatGPT / OpenAI"),
        ("openai", "ChatGPT / OpenAI"),
        ("claude", "Claude"),
        ("gemini", "Gemini / Google"),
        ("google", "Gemini / Google"),
        ("youtube", "YouTube"),
        ("netflix", "Netflix"),
        ("canva", "Canva"),
        ("adobe", "Adobe"),
        ("cursor", "Cursor"),
        ("capcut", "CapCut"),
        ("deepseek", "DeepSeek"),
        ("codex", "Codex"),
        ("veo", "Veo"),
    ]
    for key, label in mapping:
        if key in name:
            return label
    return "Khác"


def _guess_logo_text(product_name: str) -> str:
    brand = _guess_brand_name(product_name)
    brand_map = {
        "ChatGPT / OpenAI": "◎",
        "Claude": "✺",
        "Gemini / Google": "✦",
        "YouTube": "▶",
        "Netflix": "N",
        "Canva": "C",
        "Adobe": "A",
        "Cursor": "⌁",
        "CapCut": "✕",
        "DeepSeek": "DS",
        "Codex": "CX",
        "Veo": "V",
        "Khác": "MM",
    }
    return brand_map.get(brand, "MM")


def build_product_row(
    product: dict[str, Any],
    featured_ids: set[str],
    *,
    pricing_record: dict[str, Any] | None = None,
    usd_rate: int | None = None,
) -> dict[str, Any]:
    product_id = str(product.get("_id", ""))
    product_name = str(product.get("product_name", "Sản phẩm"))
    source_price_vnd_direct = int(product.get("source_price_vnd") or product.get("price") or product.get("base_price") or 0)
    rate = max(1, int(usd_rate or get_usd_to_vnd_rate()))
    source_price_usd = source_price_vnd_direct / rate if source_price_vnd_direct > 0 else float(product.get("source_price_usd") or 0)

    # Fast path for Pricing table/export: CatalogService already persisted the
    # snapshot while refreshing the catalog. Reuse one bulk-loaded DB row per
    # product instead of reopening SQLite 4-6 times for every table row.
    pricing = pricing_record
    if pricing is None:
        save_product_snapshot(product_id=product_id, product_name=product_name, source_price_usd=source_price_usd)
        pricing = get_product_pricing(product_id)
    if pricing is None:
        raise RuntimeError(f"Không đọc được giá của {product_name}.")

    source_price_vnd = int(pricing.get("source_price_vnd") or source_price_vnd_direct or 0)
    calculated_price_vnd = int(pricing.get("calculated_price_vnd") or 0)
    effective_price_vnd = int(pricing.get("effective_price_vnd") or calculated_price_vnd or 0)
    pricing_mode = str(pricing.get("pricing_mode") or "smart_auto")
    manual_price_vnd = pricing.get("manual_price_vnd")
    fixed_profit_vnd = pricing.get("fixed_profit_vnd")
    configured_percent = pricing.get("profit_percent")
    profit_vnd = effective_price_vnd - source_price_vnd
    profit_percent_on_cost = (profit_vnd / source_price_vnd * 100) if source_price_vnd > 0 else 0
    margin_percent = (profit_vnd / effective_price_vnd * 100) if effective_price_vnd > 0 else 0
    mode_value = None
    if pricing_mode == "manual":
        mode_value = manual_price_vnd
    elif pricing_mode == "fixed_profit":
        mode_value = fixed_profit_vnd
    elif pricing_mode == "percent":
        mode_value = configured_percent

    stats = product.get("stats") or {}
    available = int(product.get("available", stats.get("available", 0)) or 0)

    return {
        "id": product_id,
        "name": product_name,
        "provider": str(product.get("provider") or "taikhoan"),
        "provider_label": str(product.get("provider_label") or "taikhoan.app"),
        "external_product_id": product.get("external_product_id"),
        "external_variant_id": product.get("external_variant_id"),
        "brand_name": _guess_brand_name(product_name),
        "logo_text": _guess_logo_text(product_name),
        "source_usd": round(source_price_usd, 3),
        "source_vnd": source_price_vnd,
        "calculated_vnd": calculated_price_vnd,
        "manual_vnd": int(manual_price_vnd) if manual_price_vnd is not None and pricing_mode == "manual" else None,
        "effective_vnd": effective_price_vnd,
        "available": available,
        "pricing_mode": pricing_mode,
        "pricing_mode_label": MODE_LABELS.get(pricing_mode, pricing_mode),
        "mode_value": mode_value,
        "fixed_profit_vnd": fixed_profit_vnd,
        "configured_percent": configured_percent,
        "profit_vnd": profit_vnd,
        "profit_percent": profit_percent_on_cost,
        "margin_percent": margin_percent,
        "is_loss": profit_vnd < 0,
        "description": product.get("description", ""),
        "product_type": product.get("slotProductType", "account"),
        "requires_email": bool(product.get("requiresCustomerEmail", False)),
        "featured": product_id in featured_ids,
    }

def summarize_dashboard(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    custom = sum(1 for row in rows if row["pricing_mode"] != "smart_auto")
    in_stock = sum(1 for row in rows if int(row.get("available") or 0) > 0)
    low_stock = sum(1 for row in rows if 0 < int(row.get("available") or 0) <= 5)
    loss = sum(1 for row in rows if row.get("is_loss"))
    featured = sum(1 for row in rows if row.get("featured"))
    return {
        "total": total,
        "custom": custom,
        "in_stock": in_stock,
        "low_stock": low_stock,
        "loss": loss,
        "featured": featured,
    }


def _localized_product_message(
    lang: str,
    product: dict[str, Any],
    note: str = "",
    *,
    stock_delta: int | None = None,
) -> str:
    """Tạo nội dung broadcast theo một form bán hàng thống nhất.

    Dùng plain-text để tên sản phẩm có ký tự < > & vẫn gửi an toàn.
    """
    name = str(product.get("name") or "Sản phẩm").strip()
    price = format_vnd(product.get("effective_vnd"))
    stock = max(0, int(product.get("available") or 0))
    delta = max(0, int(stock_delta or 0))
    added = delta if delta > 0 else stock
    note = str(note or "").strip()

    if lang == "en":
        lines = [
            "🔥 NEW STOCK ARRIVAL",
            "",
            f"➕ Product: {name}",
            f"💵 Current price: {price}",
            f"📦 Newly available: {added}",
            "",
            "Stock may sell out quickly. Buy now!!!",
        ]
        if note:
            lines += ["", f"📝 {note}"]
        return "\n".join(lines)

    if lang == "zh":
        lines = [
            "🔥 新货到店",
            "",
            f"➕ 产品：{name}",
            f"💵 当前价格：{price}",
            f"📦 本次到货：{added}",
            "",
            "库存可能很快售罄。立即购买！！！",
        ]
        if note:
            lines += ["", f"📝 {note}"]
        return "\n".join(lines)

    lines = [
        "🔥 HÀNG MỚI VỀ",
        "",
        f"➕ Sản phẩm: {name}",
        f"💵 Giá hiện tại: {price}",
        f"📦 Kho vừa có: {added}",
        "",
        "Số lượng có thể hết nhanh. Mua Ngay!!!",
    ]
    if note:
        lines += ["", f"📝 {note}"]
    return "\n".join(lines)

def _product_buy_keyboard(
    product: dict[str, Any],
    lang: str = "vi",
    cta_text: str = "",
) -> InlineKeyboardMarkup:
    product_id = str(product.get("id") or "").strip()
    price = format_vnd(product.get("effective_vnd"))
    base = str(cta_text or "").strip() or t("buy_now", lang)
    base = re.sub(r"^\s*🛒\s*", "", base).strip()
    base = re.sub(r"\s*[•|·-]\s*[0-9][0-9.,]*\s*[đ₫]?\s*$", "", base, flags=re.IGNORECASE).strip()
    label = f"🛒 {base or 'Mua Ngay'} • {price}"

    kwargs: dict[str, Any] = {
        "text": label[:64],
        "callback_data": f"pd:{product_token(product_id)}",
    }
    # Không gán style="success": Telegram sẽ dùng nền nút mặc định theo
    # theme của khách thay vì ép nền xanh. Bot API không hỗ trợ CSS hoặc
    # độ trong suốt tùy chỉnh cho inline keyboard.
    return InlineKeyboardMarkup([[InlineKeyboardButton(**kwargs)]])


async def _send_one_broadcast(
    bot: Bot,
    telegram_id: int,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    await bot.send_message(
        chat_id=int(telegram_id),
        text=text,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )


async def _broadcast_text_to_users(
    *,
    messages: dict[str, str],
    product: dict[str, Any] | None = None,
    audience: str = "all",
    active_days: int = 30,
    started_only: bool = True,
    cta_text: str = "",
) -> tuple[int, int, int]:
    users = list_all_users()
    if not settings.bot_token:
        raise RuntimeError("Chưa cấu hình TELEGRAM_BOT_TOKEN.")

    if audience == "active":
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(active_days)))
        filtered = []
        for user in users:
            raw = str(user.get("updated_at") or user.get("created_at") or "")
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt >= cutoff:
                    filtered.append(user)
            except Exception:
                continue
        users = filtered

    # bot_users chỉ được tạo sau khi user đã tương tác với bot. Checkbox này
    # được giữ đúng UI mẫu; khi bật, danh sách hiện tại đã thỏa điều kiện.
    _ = started_only

    bot = Bot(token=settings.bot_token)
    success = 0
    failed = 0
    first_error: str | None = None
    base_log_text = messages.get("vi") or messages.get("en") or messages.get("zh") or ""
    broadcast_id = create_broadcast_log(
        broadcast_type="product" if product else "global",
        product_id=product.get("id") if product else None,
        product_name=product.get("name") if product else None,
        message_text=base_log_text,
        sent_total=0,
    )

    for user in users:
        lang = str(user.get("preferred_language") or "vi").lower()
        if lang not in {"vi", "en", "zh"}:
            lang = "vi"
        text = (messages.get(lang) or messages.get("vi") or "").strip()
        if not text:
            text = _localized_product_message(lang, product, "") if product else t("broadcast_global_title", lang)
        try:
            reply_markup = (
                _product_buy_keyboard(product, lang, cta_text)
                if product and product.get("id")
                else None
            )
            await _send_one_broadcast(
                bot,
                int(user["telegram_id"]),
                text,
                reply_markup=reply_markup,
            )
            log_broadcast_target(
                broadcast_id=broadcast_id,
                telegram_id=int(user["telegram_id"]),
                language_code=lang,
                status="sent",
            )
            success += 1
        except Exception as exc:
            if first_error is None:
                first_error = str(exc)
            log_broadcast_target(
                broadcast_id=broadcast_id,
                telegram_id=int(user["telegram_id"]),
                language_code=lang,
                status="failed",
                error_text=str(exc)[:800],
            )
            failed += 1

    with get_connection() as connection:
        connection.execute("UPDATE bot_broadcast_logs SET sent_total = ? WHERE id = ?", (success, broadcast_id))

    if users and success == 0 and failed > 0:
        reason = first_error or "Telegram từ chối toàn bộ tin nhắn."
        raise RuntimeError(f"Không gửi được cho user nào. Lỗi đầu tiên: {reason}")

    return success, failed, len(users)


async def _send_test_message(
    *,
    messages: dict[str, str],
    product: dict[str, Any] | None = None,
    cta_text: str = "",
) -> None:
    if not settings.admin_telegram_id:
        raise RuntimeError("Chưa cấu hình ADMIN_TELEGRAM_ID.")
    if not settings.bot_token:
        raise RuntimeError("Chưa cấu hình TELEGRAM_BOT_TOKEN.")
    bot = Bot(token=settings.bot_token)
    text = (messages.get("vi") or messages.get("en") or messages.get("zh") or "").strip()
    if not text:
        text = _localized_product_message("vi", product, "") if product else t("broadcast_global_title", "vi")
    reply_markup = (
        _product_buy_keyboard(product, "vi", cta_text)
        if product and product.get("id")
        else None
    )
    await _send_one_broadcast(
        bot,
        settings.admin_telegram_id,
        text,
        reply_markup=reply_markup,
    )


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:
        return None


def _cooldown_ready(rule: dict[str, Any], now: datetime) -> bool:
    last_sent = _parse_iso(rule.get("last_sent_at"))
    if not last_sent:
        return True
    cooldown = max(0, int(rule.get("cooldown_minutes") or 0))
    return now >= last_sent + timedelta(minutes=cooldown)


async def _process_auto_broadcast_rules_once() -> None:
    rules = list_auto_broadcast_rules(enabled_only=True)
    if not rules:
        return
    try:
        catalog = await load_catalog(force=True)
    except Exception:
        return

    raw_map = {str(item.get("_id")): item for item in catalog if item.get("_id")}
    featured_ids = hot_product_id_set()
    now = datetime.now(timezone.utc)

    for rule in rules:
        product_id = str(rule.get("product_id") or "")
        raw = raw_map.get(product_id)
        if not raw:
            continue
        try:
            row = build_product_row(raw, featured_ids)
        except Exception:
            continue

        stock = int(row.get("available") or 0)
        previous = rule.get("last_seen_stock")
        previous_stock = int(previous) if previous is not None else None
        condition_type = str(rule.get("condition_type") or "stock_increase")
        threshold = max(0, int(rule.get("threshold_value") or 0))
        pending_due = _parse_iso(rule.get("pending_due_at"))
        triggered = False
        delta = 0

        if condition_type == "stock_increase":
            if previous_stock is not None and stock > previous_stock:
                triggered = True
                delta = stock - previous_stock
        elif condition_type == "stock_gte":
            if stock >= threshold and (previous_stock is None or previous_stock < threshold):
                triggered = True

        if triggered and pending_due is None and _cooldown_ready(rule, now):
            due = now + timedelta(minutes=max(0, int(rule.get("delay_minutes") or 0)))
            update_auto_broadcast_runtime(
                product_id,
                last_trigger_stock=stock,
                last_delta=delta,
                pending_due_at=due.isoformat(),
            )
            pending_due = due

        should_cancel = condition_type == "stock_gte" and pending_due is not None and stock < threshold
        if should_cancel:
            update_auto_broadcast_runtime(product_id, pending_due_at=None)
            pending_due = None

        if pending_due is not None and now >= pending_due and stock > 0:
            current_rule = get_auto_broadcast_rule(product_id) or rule
            delta_for_message = int(current_rule.get("last_delta") or 0)
            product = {
                "id": product_id,
                "name": row.get("name") or current_rule.get("product_name") or "Sản phẩm",
                "effective_vnd": int(row.get("effective_vnd") or 0),
                "available": stock,
            }
            messages = {
                lang: _localized_product_message(lang, product, stock_delta=delta_for_message)
                for lang in ("vi", "en", "zh")
            }
            try:
                await _broadcast_text_to_users(
                    messages=messages,
                    product=product,
                    audience=str(current_rule.get("audience") or "all"),
                    active_days=int(current_rule.get("active_days") or 30),
                    started_only=bool(current_rule.get("started_only", 1)),
                    cta_text=str(current_rule.get("cta_text") or "Mua Ngay"),
                )
                update_auto_broadcast_runtime(
                    product_id,
                    pending_due_at=None,
                    last_sent_at=now.isoformat(),
                    last_delta=0,
                )
            except Exception:
                # Giữ pending để lần kiểm tra sau có thể thử lại.
                pass

        update_auto_broadcast_runtime(product_id, last_seen_stock=stock)


async def _auto_broadcast_worker() -> None:
    await asyncio.sleep(8)
    while True:
        try:
            await _process_auto_broadcast_rules_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(60)


async def _catalog_refresh_worker() -> None:
    # Warm the provider catalog once in the background so the first visit to
    # Pricing/Products normally reads RAM instead of waiting on provider APIs.
    await asyncio.sleep(0.8)
    while True:
        try:
            await load_catalog(force=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Keep serving the previous in-memory snapshot if a provider has a
            # temporary network issue; normal page routes can still retry.
            pass
        await asyncio.sleep(90)


_catalog_refresh_task: asyncio.Task | None = None


_auto_worker_task: asyncio.Task | None = None


async def _sepay_reconcile_worker() -> None:
    # Startup recovery: give the web server a moment to finish booting, then
    # reconcile recent transactions. This covers webhook downtime/restarts.
    await asyncio.sleep(10)
    while True:
        try:
            if settings.sepay_api_token:
                await reconcile_sepay_transactions(
                    hours=settings.sepay_reconcile_hours,
                    notify_callback=notify_topup_success,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            # Reconciliation is a safety net. A temporary SePay/network error
            # must never stop SmartOps or the normal webhook path.
            pass
        await asyncio.sleep(settings.sepay_reconcile_interval_seconds)


_sepay_reconcile_task: asyncio.Task | None = None


@app.on_event("startup")
async def _start_auto_broadcast_worker() -> None:
    global _auto_worker_task, _sepay_reconcile_task, _catalog_refresh_task
    await manager_bot_service.start()
    if _catalog_refresh_task is None or _catalog_refresh_task.done():
        _catalog_refresh_task = asyncio.create_task(_catalog_refresh_worker(), name="smartops-catalog-refresh")
    if _auto_worker_task is None or _auto_worker_task.done():
        _auto_worker_task = asyncio.create_task(_auto_broadcast_worker())
    if settings.sepay_api_token and (_sepay_reconcile_task is None or _sepay_reconcile_task.done()):
        _sepay_reconcile_task = asyncio.create_task(_sepay_reconcile_worker())


@app.on_event("shutdown")
async def _stop_auto_broadcast_worker() -> None:
    global _auto_worker_task, _sepay_reconcile_task, _catalog_refresh_task
    await manager_bot_service.stop()
    for task in (_auto_worker_task, _sepay_reconcile_task, _catalog_refresh_task):
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _auto_worker_task = None
    _sepay_reconcile_task = None
    _catalog_refresh_task = None


@app.get("/", response_class=HTMLResponse)
async def root_redirect(request: Request):
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin/pricing", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    error = request.query_params.get("error")
    notice = request.query_params.get("notice")
    try:
        products = await load_catalog()
        featured_ids = hot_product_id_set()
        product_ids = [str(product.get("_id")) for product in products if product.get("_id")]
        pricing_map = get_product_pricing_many(product_ids)
        usd_rate = get_usd_to_vnd_rate()
        rows = [
            build_product_row(
                product,
                featured_ids,
                pricing_record=pricing_map.get(str(product.get("_id"))),
                usd_rate=usd_rate,
            )
            for product in products if product.get("_id")
        ]
    except Exception as exc:
        rows = []
        error = f"Không thể dựng bảng giá: {exc}"

    rows.sort(key=lambda item: item["name"].lower())
    stats = summarize_dashboard(rows)

    return templates.TemplateResponse(
        request=request,
        name="prices.html",
        context={
            "products": rows,
            "stats": stats,
            "usd_to_vnd_rate": get_usd_to_vnd_rate(),
            "smart_rules": get_smart_rules(),
            "mode_labels": MODE_LABELS,
            "error": error,
            "notice": notice,
            "recent_broadcasts": recent_broadcasts(),
            "provider_status": catalog_service.provider_status,
            "active": "pricing",
            "page_title": "Sản phẩm",
            "csrf_token": (session_from_request(request) or {}).get("csrf", ""),
            "now_text": datetime.now().strftime("%H:%M · %d/%m/%Y"),
        },
    )


@app.get("/admin/content", response_class=HTMLResponse)
async def bot_content_manager(request: Request) -> HTMLResponse:
    items = []
    customized_total = 0
    enabled_total = 0
    for key, label in CONTENT_LABELS.items():
        languages = {}
        for lang in ("vi", "en", "zh"):
            row = get_bot_content(key, lang)
            is_customized = bool(row)
            is_enabled = bool(row.get("enabled", 1)) if row else True
            customized_total += 1 if is_customized else 0
            enabled_total += 1 if is_enabled else 0
            languages[lang] = {
                "content": str(row.get("content")) if row else default_content(key, lang),
                "enabled": is_enabled,
                "customized": is_customized,
            }
        items.append({
            "key": key,
            "label": label,
            "variables": AVAILABLE_VARIABLES.get(key, []),
            "languages": languages,
        })

    selected_key = request.query_params.get("key", "")
    if selected_key not in CONTENT_LABELS:
        selected_key = items[0]["key"] if items else "start"
    selected_lang = request.query_params.get("lang", "vi")
    if selected_lang not in {"vi", "en", "zh"}:
        selected_lang = "vi"
    session = session_from_request(request) or {}

    return templates.TemplateResponse(
        request=request,
        name="bot_content.html",
        context={
            "items": items,
            "selected_key": selected_key,
            "selected_lang": selected_lang,
            "command_count": len(items),
            "customized_total": customized_total,
            "enabled_total": enabled_total,
            "notice": request.query_params.get("notice"),
            "error": request.query_params.get("error"),
            "active": "content",
            "page_title": "Nội dung Bot",
            "csrf_token": session.get("csrf", ""),
            "now_text": datetime.now().strftime("%H:%M · %d/%m/%Y"),
        },
    )


@app.post("/admin/content/save")
async def bot_content_save(
    request: Request,
    content_key: str = Form(...),
    language_code: str = Form(...),
    content: str = Form(...),
    enabled: str = Form("1"),
) -> RedirectResponse:
    target = f"/admin/content?key={quote(content_key)}&lang={quote(language_code)}"
    if content_key not in CONTENT_LABELS or language_code not in {"vi", "en", "zh"}:
        return RedirectResponse(url=target + "&error=" + quote("Nội dung hoặc ngôn ngữ không hợp lệ."), status_code=303)
    clean_content = str(content or "").strip()
    if not clean_content:
        return RedirectResponse(url=target + "&error=" + quote("Nội dung không được để trống."), status_code=303)
    if len(clean_content) > 4096:
        return RedirectResponse(url=target + "&error=" + quote("Nội dung vượt quá 4.096 ký tự Telegram cho một tin nhắn."), status_code=303)
    save_bot_content(content_key, language_code, clean_content, enabled != "0")
    admin_repo.audit(
        "content.save",
        f"Cập nhật {CONTENT_LABELS[content_key]} ({language_code})",
        entity_type="bot_content",
        entity_id=f"{content_key}:{language_code}",
        metadata={"enabled": enabled != "0", "characters": len(clean_content)},
        ip_address=request.client.host if request.client else "",
    )
    return RedirectResponse(url=target + "&notice=" + quote("Đã lưu. Bot dùng nội dung mới ngay."), status_code=303)


@app.post("/admin/content/reset")
async def bot_content_reset(request: Request, content_key: str = Form(...), language_code: str = Form(...)) -> RedirectResponse:
    target = f"/admin/content?key={quote(content_key)}&lang={quote(language_code)}"
    if content_key not in CONTENT_LABELS or language_code not in {"vi", "en", "zh"}:
        return RedirectResponse(url=target + "&error=" + quote("Nội dung hoặc ngôn ngữ không hợp lệ."), status_code=303)
    reset_bot_content(content_key, language_code)
    admin_repo.audit(
        "content.reset",
        f"Khôi phục mặc định {CONTENT_LABELS[content_key]} ({language_code})",
        entity_type="bot_content",
        entity_id=f"{content_key}:{language_code}",
        ip_address=request.client.host if request.client else "",
    )
    return RedirectResponse(url=target + "&notice=" + quote("Đã khôi phục nội dung mặc định."), status_code=303)



@app.post("/refresh")
async def refresh_catalog() -> RedirectResponse:
    try:
        await load_catalog(force=True)
    except Exception as exc:
        return redirect_with_error(str(exc))
    return redirect_with_notice("Đã cập nhật danh sách sản phẩm.")


@app.post("/settings/exchange-rate")
async def update_exchange_rate(usd_to_vnd_rate: str = Form(...)) -> RedirectResponse:
    try:
        rate = parse_vnd(usd_to_vnd_rate)
        if rate is None or rate < 1000:
            raise ValueError("Tỷ giá USD/VND không hợp lệ.")
        set_usd_to_vnd_rate(rate)
        return redirect_with_notice(f"Đã cập nhật tỷ giá thành {rate:,} VND/USD.".replace(",", "."))
    except ValueError as exc:
        return redirect_with_error(str(exc))


@app.post("/prices/bulk")
async def update_bulk_prices(request: Request, product_ids: str = Form(...), pricing_mode: str = Form(...), pricing_value: str = Form("")):
    ids = [item.strip() for item in product_ids.split(",") if item.strip()]
    if not ids:
        return action_response(request, "Bạn chưa chọn sản phẩm.", success=False)
    try:
        value: int | float | None = None
        if pricing_mode in {"manual", "fixed_profit"}:
            value = parse_vnd(pricing_value)
        elif pricing_mode == "percent":
            value = parse_percent(pricing_value)
        elif pricing_mode not in {"smart_auto", "marketing_999"}:
            raise ValueError("Chế độ giá không hợp lệ.")
        for product_id in ids:
            _validate_profit_before_save(product_id, pricing_mode, value)
        for product_id in ids:
            set_product_pricing(product_id, pricing_mode, value)
        admin_repo.audit(
            "pricing.bulk_update",
            f"Cập nhật {len(ids)} sản phẩm sang {pricing_mode}",
            entity_type="product",
            entity_id=",".join(ids[:10]),
            metadata={"count": len(ids), "mode": pricing_mode, "value": value},
            ip_address=request.client.host if request.client else "",
        )
        return action_response(request, f"Đã cập nhật {len(ids)} sản phẩm.")
    except ValueError as exc:
        return action_response(request, str(exc), success=False)


@app.post("/prices/{product_id}/reset")
async def reset_product_price(product_id: str) -> RedirectResponse:
    try:
        set_product_pricing(product_id, "smart_auto")
        return redirect_with_notice("Đã đưa sản phẩm về Smart Auto.")
    except ValueError as exc:
        return redirect_with_error(str(exc))


@app.post("/prices/{product_id}")
async def update_product_price(request: Request, product_id: str, pricing_mode: str = Form("manual"), pricing_value: str = Form(""), manual_price_vnd: str = Form("")):
    try:
        if manual_price_vnd.strip() and not pricing_value.strip():
            pricing_mode = "manual"
            pricing_value = manual_price_vnd
        if not manual_price_vnd.strip() and not pricing_value.strip() and pricing_mode == "manual":
            set_manual_price(product_id, None)
            return action_response(request, "Đã quay về Smart Auto.")
        value: int | float | None = None
        if pricing_mode in {"manual", "fixed_profit"}:
            value = parse_vnd(pricing_value)
        elif pricing_mode == "percent":
            value = parse_percent(pricing_value)
        elif pricing_mode not in {"smart_auto", "marketing_999"}:
            raise ValueError("Chế độ giá không hợp lệ.")
        _validate_profit_before_save(product_id, pricing_mode, value)
        set_product_pricing(product_id, pricing_mode, value)
        admin_repo.audit(
            "pricing.product_update",
            f"Cập nhật giá sản phẩm sang {pricing_mode}",
            entity_type="product", entity_id=product_id,
            metadata={"mode": pricing_mode, "value": value},
            ip_address=request.client.host if request.client else "",
        )
        return action_response(request, "Đã lưu giá sản phẩm.")
    except ValueError as exc:
        return action_response(request, str(exc), success=False)


@app.post("/smart-rules")
async def update_smart_rules(request: Request) -> RedirectResponse:
    form = await request.form()
    current_rules = get_smart_rules()
    updated_rules: list[dict[str, Any]] = []
    try:
        for rule in current_rules:
            rule_id = int(rule["id"])
            prefix = f"rule_{rule_id}"
            min_cost = parse_vnd(str(form.get(f"{prefix}_min", rule["min_cost_vnd"])))
            max_raw = str(form.get(f"{prefix}_max", "" if rule["max_cost_vnd"] is None else rule["max_cost_vnd"]))
            max_cost = parse_vnd(max_raw, allow_empty=True)
            profit_type = str(form.get(f"{prefix}_type", rule["profit_type"]))
            if profit_type not in {"fixed", "percent"}:
                raise ValueError("Kiểu lợi nhuận không hợp lệ.")
            profit_value_raw = str(form.get(f"{prefix}_value", rule["profit_value"]))
            profit_value = float(parse_vnd(profit_value_raw) or 0) if profit_type == "fixed" else parse_percent(profit_value_raw)
            minimum_profit = parse_vnd(str(form.get(f"{prefix}_minimum_profit", rule["minimum_profit_vnd"])))
            round_to = parse_vnd(str(form.get(f"{prefix}_round", rule["round_to_vnd"])))
            enabled = str(form.get(f"{prefix}_enabled", "")) == "on"
            if max_cost is not None and min_cost is not None and max_cost < min_cost:
                raise ValueError("Giá tối đa phải lớn hơn hoặc bằng giá tối thiểu.")
            updated_rules.append({
                "id": rule_id,
                "min_cost_vnd": int(min_cost or 0),
                "max_cost_vnd": max_cost,
                "profit_type": profit_type,
                "profit_value": profit_value,
                "minimum_profit_vnd": int(minimum_profit or 0),
                "round_to_vnd": int(round_to or 1000),
                "enabled": 1 if enabled else 0,
            })
        if not any(rule["enabled"] for rule in updated_rules):
            raise ValueError("Phải bật ít nhất một quy tắc Smart Auto.")
        enabled_rules = sorted([rule for rule in updated_rules if rule["enabled"]], key=lambda rule: rule["min_cost_vnd"])
        for index, rule in enumerate(enabled_rules[:-1]):
            maximum = rule["max_cost_vnd"]
            next_minimum = enabled_rules[index + 1]["min_cost_vnd"]
            if maximum is None:
                raise ValueError("Chỉ quy tắc cuối cùng được để trống giá tối đa.")
            if maximum >= next_minimum:
                raise ValueError("Các khoảng giá Smart Auto đang bị chồng lên nhau.")
        with get_connection() as connection:
            for rule in updated_rules:
                connection.execute(
                    """
                    UPDATE smart_pricing_rules
                    SET min_cost_vnd = ?, max_cost_vnd = ?, profit_type = ?,
                        profit_value = ?, minimum_profit_vnd = ?, round_to_vnd = ?, enabled = ?
                    WHERE id = ?
                    """,
                    (
                        rule["min_cost_vnd"], rule["max_cost_vnd"], rule["profit_type"],
                        rule["profit_value"], rule["minimum_profit_vnd"], rule["round_to_vnd"],
                        rule["enabled"], rule["id"],
                    ),
                )
        return redirect_with_notice("Đã cập nhật quy tắc Smart Auto.")
    except ValueError as exc:
        return redirect_with_error(str(exc))


@app.post("/products/{product_id}/display-name")
async def update_product_display_name(
    request: Request,
    product_id: str,
    display_name: str = Form(...),
):
    try:
        clean_name = set_product_display_name(product_id, display_name)
        catalog_cache["expires_at"] = 0.0
        catalog_service.clear_cache()
        admin_repo.audit(
            "product.rename_display",
            f"Đổi tên hiển thị sản phẩm thành {clean_name}",
            entity_type="product",
            entity_id=product_id,
            metadata={"display_name": clean_name},
            ip_address=request.client.host if request.client else "",
        )
        return action_response(
            request,
            "Đã đổi tên sản phẩm.",
            data={"product_id": product_id, "display_name": clean_name},
        )
    except ValueError as exc:
        return action_response(request, str(exc), success=False)


@app.post("/products/{product_id}/feature-toggle")
async def feature_toggle(request: Request, product_id: str, featured: str = Form("0")):
    if str(featured) == "1":
        add_hot_product(product_id)
        return action_response(request, "Đã thêm sản phẩm vào nhóm hot.", data={"featured": True})
    remove_hot_product(product_id)
    return action_response(request, "Đã bỏ sản phẩm khỏi nhóm hot.", data={"featured": False})


@app.get("/export.xlsx")
async def export_excel() -> StreamingResponse:
    try:
        products = await load_catalog()
        featured_ids = hot_product_id_set()
        product_ids = [str(product.get("_id")) for product in products if product.get("_id")]
        pricing_map = get_product_pricing_many(product_ids)
        usd_rate = get_usd_to_vnd_rate()
        rows = [
            build_product_row(
                product,
                featured_ids,
                pricing_record=pricing_map.get(str(product.get("_id"))),
                usd_rate=usd_rate,
            )
            for product in products if product.get("_id")
        ]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể xuất dữ liệu: {exc}") from exc

    output = StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["Sản phẩm", "Giá vốn (VND)", "Giá vốn (USD)", "Chế độ giá", "Giá bán", "Lợi nhuận", "Tồn kho", "Hot"])
    for row in rows:
        writer.writerow([
            row["name"], row["source_vnd"], row["source_usd"], row["pricing_mode_label"],
            row["effective_vnd"], row["profit_vnd"], row["available"], "Có" if row["featured"] else "Không"
        ])
    payload = output.getvalue().encode("utf-8")
    return StreamingResponse(
        iter([payload]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=taphoaMMO-pricing.csv"},
    )


def _message_pack(message_vi: str, message_en: str, message_zh: str) -> dict[str, str]:
    return {
        "vi": str(message_vi or "").strip(),
        "en": str(message_en or "").strip(),
        "zh": str(message_zh or "").strip(),
    }


@app.post("/broadcast/product")
async def broadcast_product(
    request: Request,
    product_id: str = Form(...),
    product_name: str = Form(...),
    sale_price_vnd: str = Form(...),
    available: str = Form("0"),
    message_vi: str = Form(""),
    message_en: str = Form(""),
    message_zh: str = Form(""),
    audience: str = Form("all"),
    active_days: int = Form(30),
    started_only: str | None = Form(None),
    cta_text: str = Form(""),
):
    try:
        product = {
            "id": product_id,
            "name": product_name,
            "effective_vnd": parse_vnd(sale_price_vnd) or 0,
            "available": parse_vnd(available) or 0,
        }
        messages = _message_pack(message_vi, message_en, message_zh)
        if not any(messages.values()):
            messages = {lang: _localized_product_message(lang, product, "") for lang in ("vi", "en", "zh")}
        success, failed, total = await _broadcast_text_to_users(
            messages=messages,
            product=product,
            audience=audience,
            active_days=active_days,
            started_only=started_only is not None,
            cta_text=cta_text,
        )
        return action_response(
            request,
            f"Đã gửi quảng cáo cho {success}/{total} user. Lỗi: {failed}.",
            data={"sent": success, "failed": failed, "total": total, "product_id": product_id},
        )
    except Exception as exc:
        return action_response(request, f"Không gửi được broadcast sản phẩm: {exc}", success=False)


@app.post("/broadcast/product/test")
async def broadcast_product_test(
    request: Request,
    product_id: str = Form(...),
    product_name: str = Form(...),
    sale_price_vnd: str = Form(...),
    available: str = Form("0"),
    message_vi: str = Form(""),
    message_en: str = Form(""),
    message_zh: str = Form(""),
    cta_text: str = Form(""),
):
    try:
        product = {
            "id": product_id,
            "name": product_name,
            "effective_vnd": parse_vnd(sale_price_vnd) or 0,
            "available": parse_vnd(available) or 0,
        }
        messages = _message_pack(message_vi, message_en, message_zh)
        if not any(messages.values()):
            messages = {lang: _localized_product_message(lang, product, "") for lang in ("vi", "en", "zh")}
        await _send_test_message(messages=messages, product=product, cta_text=cta_text)
        return action_response(request, "Đã gửi bản test tới admin.", data={"product_id": product_id})
    except Exception as exc:
        return action_response(request, f"Không gửi được bản test: {exc}", success=False)


@app.post("/broadcast/global")
async def broadcast_global(
    request: Request,
    message_vi: str = Form(""),
    message_en: str = Form(""),
    message_zh: str = Form(""),
    audience: str = Form("all"),
    active_days: int = Form(30),
    started_only: str | None = Form(None),
):
    messages = _message_pack(message_vi, message_en, message_zh)
    if not any(messages.values()):
        return action_response(request, "Bạn chưa nhập nội dung cần gửi.", success=False)
    try:
        success, failed, total = await _broadcast_text_to_users(
            messages=messages,
            audience=audience,
            active_days=active_days,
            started_only=started_only is not None,
        )
        return action_response(
            request,
            f"Đã gửi thông báo cho {success}/{total} user. Lỗi: {failed}.",
            data={"sent": success, "failed": failed, "total": total},
        )
    except Exception as exc:
        return action_response(request, f"Không gửi được broadcast: {exc}", success=False)


@app.post("/broadcast/global/test")
async def broadcast_global_test(
    request: Request,
    message_vi: str = Form(""),
    message_en: str = Form(""),
    message_zh: str = Form(""),
):
    messages = _message_pack(message_vi, message_en, message_zh)
    if not any(messages.values()):
        return action_response(request, "Bạn chưa nhập nội dung cần gửi.", success=False)
    try:
        await _send_test_message(messages=messages)
        return action_response(request, "Đã gửi bản test tới admin.")
    except Exception as exc:
        return action_response(request, f"Không gửi được bản test: {exc}", success=False)


@app.get("/broadcast/rule/{product_id}")
async def get_broadcast_rule(product_id: str) -> dict[str, Any]:
    rule = get_auto_broadcast_rule(product_id)
    return {"success": True, "rule": rule}


@app.post("/broadcast/rule/save")
async def save_broadcast_rule(
    request: Request,
    product_id: str = Form(...),
    product_name: str = Form(...),
    enabled: str | None = Form(None),
    condition_type: str = Form("stock_increase"),
    threshold_value: int = Form(1),
    delay_minutes: int = Form(0),
    cooldown_minutes: int = Form(180),
    audience: str = Form("all"),
    active_days: int = Form(30),
    started_only: str | None = Form(None),
    cta_text: str = Form("Mua Ngay"),
):
    if condition_type not in {"stock_increase", "stock_gte"}:
        return action_response(request, "Điều kiện tự động không hợp lệ.", success=False)
    try:
        rule = save_auto_broadcast_rule(
            product_id=product_id,
            product_name=product_name,
            enabled=enabled is not None,
            condition_type=condition_type,
            threshold_value=max(0, int(threshold_value)),
            delay_minutes=max(0, int(delay_minutes)),
            cooldown_minutes=max(0, int(cooldown_minutes)),
            audience=audience,
            active_days=max(1, int(active_days)),
            started_only=started_only is not None,
            cta_text=cta_text,
        )
        return action_response(
            request,
            "Đã lưu tự động gửi cho sản phẩm này.",
            data={"rule": rule},
        )
    except Exception as exc:
        return action_response(request, f"Không lưu được tự động gửi: {exc}", success=False)


@app.post("/broadcast/rule/disable")
async def disable_broadcast_rule(request: Request, product_id: str = Form(...)):
    try:
        disable_auto_broadcast_rule(product_id)
        return action_response(request, "Đã tắt tự động gửi cho sản phẩm này.")
    except Exception as exc:
        return action_response(request, f"Không tắt được tự động gửi: {exc}", success=False)


TOPUP_CODE_PATTERN = re.compile(rf"\b{re.escape(settings.topup_prefix)}[A-Z0-9]+\b", re.IGNORECASE)


def _extract_sepay_content(payload: dict[str, Any]) -> str:
    for key in ("content", "transactionContent", "description", "transferContent", "code"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _extract_sepay_amount(payload: dict[str, Any]) -> int:
    for key in ("transferAmount", "amount", "creditAmount"):
        value = payload.get(key)
        if value is None:
            continue
        try:
            return int(float(str(value).replace(",", "")))
        except (TypeError, ValueError):
            continue
    return 0


def _extract_sepay_transaction_id(payload: dict[str, Any]) -> str:
    for key in ("id", "transactionId", "referenceCode", "referenceNumber"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return "payload-" + hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


async def _notify_topup_success(result: dict[str, Any]) -> None:
    telegram_id = result.get("telegram_id")
    if not telegram_id or not settings.bot_token:
        return
    amount = int(result.get("amount_vnd") or 0)
    balance = int(result.get("new_balance") or 0)
    code = str(result.get("request_code") or "")
    text = (
        "✅ NẠP TIỀN THÀNH CÔNG\n\n"
        f"💰 Số tiền: {amount:,}đ\n"
        f"🧾 Mã nạp: {code}\n"
        f"💳 Số dư mới: {balance:,}đ"
    ).replace(",", ".")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(f"https://api.telegram.org/bot{settings.bot_token}/sendMessage", json={"chat_id": int(telegram_id), "text": text})
    except Exception:
        pass


@app.post("/webhook/sepay")
@app.post("/webhook/sepay-taikhoan")
async def sepay_webhook(request: Request) -> dict[str, Any]:
    if not settings.sepay_api_key:
        raise HTTPException(status_code=503, detail="Chưa cấu hình SEPAY_API_KEY")
    authorization = request.headers.get("Authorization", "")
    expected = f"Apikey {settings.sepay_api_key}"
    if not hmac.compare_digest(authorization.strip(), expected):
        raise HTTPException(status_code=401, detail="API Key không hợp lệ")
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Payload JSON không hợp lệ") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload phải là object JSON")
    transfer_type = str(payload.get("transferType") or payload.get("type") or "").lower()
    if transfer_type and transfer_type not in {"in", "income", "credit"}:
        return {"success": True, "status": "ignored_outgoing"}
    content = _extract_sepay_content(payload)
    match = TOPUP_CODE_PATTERN.search(content.upper())
    if not match:
        return {"success": True, "status": "ignored_no_topup_code"}
    amount = _extract_sepay_amount(payload)
    if amount <= 0:
        return {"success": True, "status": "ignored_invalid_amount"}
    result = process_sepay_payment(
        sepay_transaction_id=_extract_sepay_transaction_id(payload),
        request_code=match.group(0).upper(),
        amount_vnd=amount,
        transfer_content=content,
        raw_payload=json.dumps(payload, ensure_ascii=False, sort_keys=True),
    )
    if result.get("result") == "credited":
        await _notify_topup_success(result)
    return {"success": True, "status": result.get("result"), "request_code": match.group(0).upper()}


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "providers": {
            "taikhoan": bool(settings.taikhoan_api_key),
            "datammo": settings.datammo_configured,
        },
        "topup_prefix": settings.topup_prefix,
        "webhook": "/webhook/sepay-taikhoan",
        "port": settings.server_port,
    }


if __name__ == "__main__":
    uvicorn.run("price_server:app", host="127.0.0.1", port=settings.server_port, reload=False)
