from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from telegram import Bot

from app.admin import repository as repo
from app.admin.security import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    admin_is_configured,
    clear_login_failures,
    client_ip,
    create_session_token,
    login_allowed,
    record_login_failure,
    session_from_request,
    set_admin_password,
    verify_password,
)
from app.config import PROJECT_DIR, settings
from app.database import approve_sepay_payment, mark_topup_paid
from app.services.catalog_service import catalog_service
from app.services.canboso_service import canboso_service
from app.services.datammo_service import datammo_service
from app.services.taikhoan_service import taikhoan_service
from app.services.manager_bot_service import manager_bot_service
from app.services.membership_gate import (
    membership_gate_config,
    normalize_chat_ref,
    normalize_join_url,
    verify_membership_chat,
)
from app.services.sepay_reconcile import reconcile_sepay_transactions, notify_topup_success
from pricing import get_product_pricing

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(PROJECT_DIR) / "templates"))


def _fmt_vnd(value: Any) -> str:
    try:
        return f"{int(value or 0):,}".replace(",", ".") + "đ"
    except (TypeError, ValueError):
        return "0đ"


# Database timestamps are stored in UTC (utc_now_iso).
# Vietnam does not use daylight-saving time, so a fixed UTC+7 timezone is
# both correct and more portable than ZoneInfo on Windows installations.
VN_TZ = timezone(timedelta(hours=7))


def _to_vietnam_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None

    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        # SQLite rows use ISO 8601. Also accept the common trailing Z form.
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            # Compatibility with older rows that may have been stored without
            # an ISO separator/timezone.
            parsed = None
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            if parsed is None:
                return None

    # All timestamps written by the bot are UTC. Treat legacy naive rows as
    # UTC too, otherwise deployment on a UTC server and Windows local machine
    # would display different times for the same order.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(VN_TZ)


def _fmt_dt(value: Any) -> str:
    parsed = _to_vietnam_datetime(value)
    if parsed is None:
        return "—"
    return parsed.strftime("%d/%m/%Y · %H:%M")


def _status_label(value: Any) -> str:
    status = str(value or "").lower()
    return {
        "completed":"Hoàn thành","success":"Hoàn thành","delivered":"Đã giao","done":"Hoàn thành",
        "purchasing":"Đang mua","processing":"Đang xử lý","pending":"Chờ xử lý",
        "failed":"Thất bại","refunded":"Đã hoàn tiền","cancelled":"Đã hủy","canceled":"Đã hủy",
        "credited":"Đã cộng tiền","pending_approval":"Chờ duyệt nạp",
        "unmatched":"Chưa ghép khách","amount_mismatch":"Sai số tiền",
        "request_already_paid":"Mã đã thanh toán","request_pending_approval":"Mã đang chờ duyệt",
        "duplicate":"Trùng giao dịch",
    }.get(status, str(value or "Không rõ"))


templates.env.filters["vnd"] = _fmt_vnd
templates.env.filters["dt"] = _fmt_dt
templates.env.filters["status_label"] = _status_label


def _base_context(request: Request, *, active: str, title: str, **extra: Any) -> dict[str, Any]:
    session = session_from_request(request) or {}
    return {
        "request": request,
        "active": active,
        "page_title": title,
        "csrf_token": session.get("csrf", ""),
        "notice": request.query_params.get("notice"),
        "error": request.query_params.get("error"),
        "now_text": datetime.now(VN_TZ).strftime("%H:%M · %d/%m/%Y"),
        **extra,
    }


def _go(path: str, message: str, *, error: bool = False) -> RedirectResponse:
    key = "error" if error else "notice"
    return RedirectResponse(f"{path}?{key}={quote(message)}", status_code=303)


@router.get("/admin/setup", response_class=HTMLResponse)
async def admin_setup_page(request: Request) -> HTMLResponse:
    if admin_is_configured():
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request=request, name="admin/setup.html", context={"request":request,"error":request.query_params.get("error")})


@router.post("/admin/setup")
async def admin_setup(request: Request, password: str = Form(...), password_confirm: str = Form(...)):
    if admin_is_configured():
        return RedirectResponse("/login", status_code=303)
    if password != password_confirm:
        return _go("/admin/setup", "Mật khẩu xác nhận không khớp.", error=True)
    try:
        set_admin_password(password)
        repo.audit("admin.setup", "Đã tạo mật khẩu quản trị SmartOps", ip_address=client_ip(request))
    except ValueError as exc:
        return _go("/admin/setup", str(exc), error=True)
    return _go("/login", "Đã tạo mật khẩu. Hãy đăng nhập.")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    if not admin_is_configured():
        return RedirectResponse("/admin/setup", status_code=303)
    if session_from_request(request):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(request=request, name="admin/login.html", context={"request":request,"notice":request.query_params.get("notice"),"error":request.query_params.get("error")})


@router.post("/login")
async def login(request: Request, password: str = Form(...)):
    allowed, wait = login_allowed(request)
    if not allowed:
        return _go("/login", f"Đăng nhập sai quá nhiều lần. Thử lại sau {wait} giây.", error=True)
    if not verify_password(password):
        record_login_failure(request)
        repo.audit("admin.login_failed", "Đăng nhập quản trị thất bại", ip_address=client_ip(request))
        return _go("/login", "Mật khẩu không đúng.", error=True)
    clear_login_failures(request)
    token, _ = create_session_token()
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_MAX_AGE, httponly=True,
        samesite="lax", secure=request.url.scheme == "https", path="/",
    )
    repo.audit("admin.login", "Đăng nhập SmartOps thành công", ip_address=client_ip(request))
    return response


@router.post("/logout")
async def logout(request: Request):
    response = RedirectResponse("/login?notice=" + quote("Đã đăng xuất."), status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@router.get("/admin", response_class=HTMLResponse)
async def overview(request: Request) -> HTMLResponse:
    metrics = repo.dashboard_metrics()
    live_products: list[dict[str, Any]] = []
    catalog_error = ""
    try:
        live_products = await catalog_service.get_products()
    except Exception as exc:
        catalog_error = str(exc)
    low_stock = sum(1 for p in live_products if 0 < int(p.get("stock") or 0) <= 5)
    out_stock = sum(1 for p in live_products if int(p.get("stock") or 0) <= 0)
    alerts: list[dict[str, Any]] = []
    if metrics["orders_pending"]:
        alerts.append({"level":"critical","title":f"{metrics['orders_pending']} đơn đang chờ xử lý","text":"Mở danh sách đơn để kiểm tra trạng thái nguồn.","href":"/admin/orders?status=processing"})
    if metrics.get("payment_pending_approval"):
        alerts.append({"level":"warning","title":f"{metrics['payment_pending_approval']} giao dịch đang chờ duyệt nạp","text":"SePay đã xác nhận tiền vào; user chỉ được cộng sau khi admin duyệt.","href":"/admin/payments/approvals"})
    if metrics.get("payment_review_issues"):
        alerts.append({"level":"critical","title":f"{metrics['payment_review_issues']} giao dịch cần đối soát","text":"Có giao dịch chưa ghép, sai số tiền hoặc mã đã dùng.","href":"/admin/payments"})
    if metrics["loss_products"]:
        alerts.append({"level":"critical","title":f"{metrics['loss_products']} sản phẩm đang bán dưới giá vốn","text":"Profit Guard đã đánh dấu để bạn xử lý ngay.","href":"/admin/products?risk=loss"})
    if low_stock:
        alerts.append({"level":"warning","title":f"{low_stock} sản phẩm sắp hết hàng","text":"Kho hiện còn từ 1 đến 5 sản phẩm.","href":"/admin/products?stock=low"})
    if out_stock:
        alerts.append({"level":"info","title":f"{out_stock} sản phẩm đang hết hàng","text":"Kiểm tra nguồn hoặc tạm dừng quảng cáo.","href":"/admin/products?stock=out"})
    if catalog_error:
        alerts.append({"level":"critical","title":"Đồng bộ catalog đang lỗi","text":catalog_error,"href":"/admin/system"})
    return templates.TemplateResponse(request=request, name="admin/dashboard.html", context=_base_context(request,active="overview",title="Tổng quan điều hành",metrics=metrics,alerts=alerts,catalog_error=catalog_error,provider_status=catalog_service.provider_status))


@router.get("/admin/products", response_class=HTMLResponse)
async def products(request: Request, q: str = "", provider: str = "", stock: str = "", risk: str = "") -> HTMLResponse:
    products_data: list[dict[str, Any]] = []
    error = ""
    try:
        products_data = await catalog_service.get_products()
    except Exception as exc:
        error = str(exc)
    ops = repo.product_ops_map(); guard = repo.profit_guard_settings()
    rows=[]
    all_rows=[]
    for item in products_data:
        pricing=get_product_pricing(str(item.get("id"))) or {}
        source=int(item.get("source_vnd") or pricing.get("source_price_vnd") or 0)
        sale=int(item.get("sale_price_vnd") or pricing.get("effective_price_vnd") or 0)
        profit=sale-source
        op=ops.get(str(item.get("id")),{})
        row={**item,"source_vnd":source,"sale_vnd":sale,"profit_vnd":profit,"margin_percent":round(profit/source*100,1) if source else 0,"paused":bool(op.get("is_paused")),"pricing_mode":pricing.get("pricing_mode","smart_auto")}
        all_rows.append(row)
        if q and q.lower() not in str(row.get("name","")).lower(): continue
        if provider and str(row.get("provider")) != provider: continue
        if stock == "low" and not (0 < int(row.get("stock") or 0) <= 5): continue
        if stock == "out" and int(row.get("stock") or 0) > 0: continue
        if stock == "in" and int(row.get("stock") or 0) <= 0: continue
        if risk == "loss" and profit >= 0: continue
        if risk == "low_margin" and not (0 <= profit < guard["min_profit_vnd"]): continue
        rows.append(row)
    stats={"total":len(all_rows),"in_stock":sum(1 for p in all_rows if int(p.get("stock") or 0)>0),"paused":sum(1 for p in all_rows if p.get("paused")),"loss":sum(1 for p in all_rows if int(p.get("profit_vnd") or 0)<0)}
    return templates.TemplateResponse(request=request,name="admin/products.html",context=_base_context(request,active="products",title="Sản phẩm",products=rows,stats=stats,filters={"q":q,"provider":provider,"stock":stock,"risk":risk},guard=guard,catalog_error=error,provider_status=catalog_service.provider_status))


@router.post("/admin/products/refresh")
async def product_refresh(request: Request):
    try:
        await catalog_service.get_products(force_refresh=True)
    except Exception as exc:
        return _go("/admin/products", f"Đồng bộ nguồn chưa hoàn tất: {exc}", error=True)
    repo.audit("catalog.refresh", "Đồng bộ catalog thủ công", entity_type="system", entity_id="catalog", ip_address=client_ip(request))
    return _go("/admin/products", "Đã đồng bộ lại danh sách sản phẩm.")


@router.post("/admin/products/{product_id}/pause")
async def product_pause(request: Request, product_id: str, paused: str = Form("1")):
    value = paused == "1"
    repo.set_product_paused(product_id, value)
    catalog_service.clear_cache()
    repo.audit("product.pause" if value else "product.resume", "Đã tạm dừng sản phẩm" if value else "Đã mở bán lại sản phẩm", entity_type="product", entity_id=product_id, ip_address=client_ip(request))
    return _go("/admin/products", "Đã tạm dừng bán sản phẩm." if value else "Đã mở bán lại sản phẩm.")


@router.get("/admin/catalog-display", response_class=HTMLResponse)
async def catalog_display_manager(request: Request, category: str = "") -> HTMLResponse:
    products_data: list[dict[str, Any]] = []
    error = ""
    try:
        products_data = await catalog_service.get_products()
    except Exception as exc:
        error = str(exc)

    grouped: dict[str, list[dict[str, Any]]] = {}
    category_meta: dict[str, dict[str, Any]] = {}
    for item in products_data:
        slug = str(item.get("category") or "other")
        grouped.setdefault(slug, []).append(item)
        category_meta.setdefault(slug, {
            "slug": slug,
            "name": str(item.get("category_name") or slug),
            "icon": str(item.get("category_icon") or "📦"),
        })

    categories = []
    for slug, items in grouped.items():
        meta = category_meta[slug]
        categories.append({**meta, "count": len(items)})
    categories.sort(key=lambda row: (str(row["name"]).lower(), row["slug"]))

    available_slugs = {row["slug"] for row in categories}
    if not category or category not in available_slugs:
        category = "chatgpt" if "chatgpt" in available_slugs else (categories[0]["slug"] if categories else "other")

    category_products = list(grouped.get(category, []))
    rules = repo.sync_catalog_display_products(category, category_products)
    setting = repo.catalog_display_setting(category)
    signals = repo.catalog_product_sales_signals([
        str(item.get("id") or "") for item in category_products
    ])

    base_products = sorted(
        category_products,
        key=lambda item: (
            int(rules.get(str(item.get("id")), {}).get("base_position") or 999999),
            str(item.get("name") or "").lower(),
        ),
    )

    preview_products = catalog_service._apply_category_display_rules(category, category_products)
    preview_rank = {
        str(item.get("id")): index
        for index, item in enumerate(preview_products, start=1)
    }

    if setting.get("display_mode") == "manual":
        manager_sequence = base_products
    else:
        preview_ids = {str(item.get("id")) for item in preview_products}
        remainder = [item for item in category_products if str(item.get("id")) not in preview_ids]
        remainder.sort(key=lambda item: (
            0 if int(rules.get(str(item.get("id")), {}).get("is_visible", 1)) else 1,
            0 if int(rules.get(str(item.get("id")), {}).get("is_pinned", 0)) else 1,
            int(item.get("stock") or 0) <= 0,
            int(rules.get(str(item.get("id")), {}).get("base_position") or 999999),
            str(item.get("name") or "").lower(),
        ))
        manager_sequence = [*preview_products, *remainder]

    manager_rows: list[dict[str, Any]] = []
    for item in manager_sequence:
        product_id = str(item.get("id") or "")
        rule = rules.get(product_id, {})
        signal = signals.get(product_id, {})
        manager_rows.append({
            **item,
            "is_visible": bool(int(rule.get("is_visible", 1))),
            "is_pinned": bool(int(rule.get("is_pinned", 0))),
            "base_position": int(rule.get("base_position") or 0),
            "smart_rank": int(preview_rank.get(product_id, 0)),
            "sold_7d": int(signal.get("sold_7d") or 0),
            "sold_30d": int(signal.get("sold_30d") or 0),
            "is_hot": bool(int(signal.get("is_hot") or 0)),
        })

    selected_meta = category_meta.get(category, {"slug": category, "name": category, "icon": "📦"})

    return templates.TemplateResponse(
        request=request,
        name="admin/catalog_display.html",
        context=_base_context(
            request,
            active="catalog_display",
            title="Hiển thị Bot",
            categories=categories,
            selected_category=selected_meta,
            products=manager_rows,
            preview_products=preview_products,
            setting=setting,
            catalog_error=error,
        ),
    )


@router.post("/admin/catalog-display/save")
async def catalog_display_save(
    request: Request,
    category: str = Form(...),
    display_mode: str = Form("smart"),
    sort_strategy: str = Form("balanced"),
    page_size: int = Form(4),
    max_visible: int = Form(0),
    soldout_behavior: str = Form("push_bottom"),
    product_order: str = Form("[]"),
    visible_product: list[str] = Form(default=[]),
    pinned_product: list[str] = Form(default=[]),
):
    try:
        parsed = json.loads(product_order or "[]")
        if not isinstance(parsed, list):
            raise ValueError("product_order phải là danh sách")
        ordered_ids = [str(value) for value in parsed]
        repo.save_catalog_display_config(
            category=category,
            display_mode=display_mode,
            sort_strategy=sort_strategy,
            page_size=page_size,
            max_visible=max_visible,
            soldout_behavior=soldout_behavior,
            ordered_product_ids=ordered_ids,
            visible_product_ids=set(visible_product),
            pinned_product_ids=set(pinned_product),
        )
    except Exception as exc:
        return RedirectResponse(
            f"/admin/catalog-display?category={quote(category)}&error={quote('Không lưu được cấu hình: ' + str(exc))}",
            status_code=303,
        )

    repo.audit(
        "catalog.display.update",
        f"Cập nhật hiển thị Telegram cho {category}: {display_mode}/{sort_strategy}, {page_size}/trang",
        entity_type="catalog_display",
        entity_id=category,
        metadata={
            "display_mode": display_mode,
            "sort_strategy": sort_strategy,
            "page_size": page_size,
            "max_visible": max_visible,
            "soldout_behavior": soldout_behavior,
            "visible_count": len(visible_product),
            "pinned_count": len(pinned_product),
        },
        ip_address=client_ip(request),
    )
    return RedirectResponse(
        f"/admin/catalog-display?category={quote(category)}&notice={quote('Đã lưu Smart Display. Telegram dùng rule mới ngay.')}",
        status_code=303,
    )


@router.post("/admin/catalog-display/reset")
async def catalog_display_reset(request: Request, category: str = Form(...)):
    try:
        products_data = await catalog_service.get_products()
        category_products = [item for item in products_data if str(item.get("category")) == category]
        repo.sync_catalog_display_products(category, category_products)
        repo.reset_catalog_display_order(category, category_products)
    except Exception as exc:
        return RedirectResponse(
            f"/admin/catalog-display?category={quote(category)}&error={quote('Không reset được thứ tự: ' + str(exc))}",
            status_code=303,
        )
    repo.audit(
        "catalog.display.reset",
        f"Khôi phục thứ tự mặc định cho {category}",
        entity_type="catalog_display",
        entity_id=category,
        ip_address=client_ip(request),
    )
    return RedirectResponse(
        f"/admin/catalog-display?category={quote(category)}&notice={quote('Đã khôi phục vị trí mặc định. Trạng thái ẩn/hiện được giữ nguyên.')}",
        status_code=303,
    )


@router.post("/admin/profit-guard")
async def save_profit_guard(request: Request, mode: str = Form(...), min_profit_vnd: int = Form(...)):
    if mode not in {"off","warn","block"}: return _go("/admin/products","Chế độ Profit Guard không hợp lệ.",error=True)
    if min_profit_vnd < 0: return _go("/admin/products","Lợi nhuận tối thiểu không được âm.",error=True)
    repo.set_setting("profit_guard_mode",mode); repo.set_setting("profit_guard_min_vnd",str(int(min_profit_vnd)))
    repo.audit("profit_guard.update",f"Đặt Profit Guard: {mode}, tối thiểu {min_profit_vnd}",entity_type="setting",entity_id="profit_guard",ip_address=client_ip(request))
    return _go("/admin/products","Đã cập nhật Profit Guard.")


@router.get("/admin/orders", response_class=HTMLResponse)
async def orders(request: Request, q: str = "", status: str = "", provider: str = "", page: int = 1) -> HTMLResponse:
    data=repo.list_orders(search=q,status=status,provider=provider,page=page)
    return templates.TemplateResponse(request=request,name="admin/orders.html",context=_base_context(request,active="orders",title="Đơn hàng",data=data,filters={"q":q,"status":status,"provider":provider}))


@router.get("/admin/orders/{order_id}", response_class=HTMLResponse)
async def order_view(request: Request, order_id: int) -> HTMLResponse:
    order=repo.order_detail(order_id)
    if not order: raise HTTPException(status_code=404,detail="Không tìm thấy đơn hàng")
    return templates.TemplateResponse(request=request,name="admin/order_detail.html",context=_base_context(request,active="orders",title=f"Đơn {order['order_code']}",order=order))


@router.post("/admin/orders/{order_id}/note")
async def order_note(request: Request, order_id: int, note: str = Form(...)):
    try: repo.add_order_note(order_id,note)
    except ValueError as exc: return _go(f"/admin/orders/{order_id}",str(exc),error=True)
    repo.audit("order.note",f"Thêm ghi chú cho đơn #{order_id}",entity_type="order",entity_id=str(order_id),ip_address=client_ip(request))
    return _go(f"/admin/orders/{order_id}","Đã thêm ghi chú.")


@router.post("/admin/orders/{order_id}/refund")
async def order_refund(request: Request, order_id: int, reason: str = Form(...)):
    try: result=repo.admin_refund_order(order_id,reason)
    except ValueError as exc: return _go(f"/admin/orders/{order_id}",str(exc),error=True)
    repo.audit("order.refund",f"Hoàn {result['amount_vnd']}đ cho đơn #{order_id}",entity_type="order",entity_id=str(order_id),metadata=result,ip_address=client_ip(request))
    return _go(f"/admin/orders/{order_id}","Đã hoàn tiền về số dư khách hàng.")


@router.post("/admin/orders/{order_id}/message")
async def order_message(request: Request, order_id: int, message: str = Form(...)):
    order=repo.order_detail(order_id)
    if not order: return _go("/admin/orders","Không tìm thấy đơn hàng.",error=True)
    text=str(message or "").strip()
    if not text: return _go(f"/admin/orders/{order_id}","Nội dung tin nhắn đang trống.",error=True)
    try:
        async with Bot(settings.bot_token) as bot:
            message = await bot.send_message(chat_id=int(order["telegram_id"]),text=text)
    except Exception as exc:
        return _go(f"/admin/orders/{order_id}",f"Không gửi được tin: {exc}",error=True)
    repo.log_chat_message(
        int(order["telegram_id"]),
        direction="outbound",
        event_type="text",
        content=text,
        source="admin",
        metadata={"order_id": order_id, "message_id": getattr(message, "message_id", None)},
    )
    repo.audit("order.message",f"Gửi tin cho khách của đơn #{order_id}",entity_type="order",entity_id=str(order_id),ip_address=client_ip(request))
    return _go(f"/admin/orders/{order_id}","Đã gửi tin nhắn cho khách.")


@router.get("/admin/customers", response_class=HTMLResponse)
async def customers(request: Request, q: str = "", segment: str = "", page: int = 1) -> HTMLResponse:
    data=repo.list_customers(search=q,segment=segment,page=page)
    return templates.TemplateResponse(request=request,name="admin/customers.html",context=_base_context(request,active="customers",title="Khách hàng",data=data,filters={"q":q,"segment":segment}))


@router.post("/admin/customers/credit")
async def customer_credit(
    request: Request,
    telegram_id: int = Form(...),
    amount_vnd: int = Form(...),
    reason: str = Form(...),
    request_id: str = Form(""),
):
    """Quick positive balance credit from Customer 360.

    This route intentionally accepts positive values only. The existing customer
    detail adjustment route remains available for exceptional +/- corrections.
    """
    amount_vnd = int(amount_vnd)
    if amount_vnd <= 0:
        return _go("/admin/customers", "Số tiền cộng phải lớn hơn 0đ.", error=True)
    try:
        result = repo.adjust_customer_balance(
            telegram_id, amount_vnd, reason, request_id=request_id
        )
    except ValueError as exc:
        return _go("/admin/customers", str(exc), error=True)

    if result.get("duplicate"):
        return _go(
            "/admin/customers",
            f"Yêu cầu cộng {_fmt_vnd(result['amount_vnd'])} đã được xử lý trước đó; hệ thống không cộng lần hai.",
        )

    repo.audit(
        "customer.credit",
        f"Cộng {_fmt_vnd(amount_vnd)} cho user {telegram_id}; số dư {_fmt_vnd(result['before'])} → {_fmt_vnd(result['after'])}",
        entity_type="customer",
        entity_id=str(telegram_id),
        metadata={**result, "reason": reason, "request_id": request_id},
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/customers",
        f"Đã cộng {_fmt_vnd(amount_vnd)}. Số dư mới: {_fmt_vnd(result['after'])}.",
    )


@router.get("/admin/customers/{telegram_id}", response_class=HTMLResponse)
async def customer_view(request: Request, telegram_id: int) -> HTMLResponse:
    customer=repo.customer_detail(telegram_id)
    if not customer: raise HTTPException(status_code=404,detail="Không tìm thấy khách hàng")
    return templates.TemplateResponse(request=request,name="admin/customer_detail.html",context=_base_context(request,active="customers",title=customer["user"]["full_name"],customer=customer))


@router.post("/admin/customers/{telegram_id}/balance")
async def customer_balance(
    request: Request,
    telegram_id: int,
    amount_vnd: int = Form(...),
    reason: str = Form(""),
    request_id: str = Form(""),
    return_to: str = Form(""),
):
    reason_text = str(reason or "").strip()
    target = return_to if str(return_to or "").startswith("/admin/customers") else f"/admin/customers/{telegram_id}"
    try:
        result = repo.adjust_customer_balance(
            telegram_id, amount_vnd, reason_text, request_id=request_id
        )
    except ValueError as exc:
        return _go(target, str(exc), error=True)

    if result.get("duplicate"):
        return _go(
            target,
            f"Yêu cầu điều chỉnh {_fmt_vnd(result['amount_vnd'])} đã được xử lý trước đó; hệ thống không áp dụng lần hai.",
        )

    notify_status = "skipped"
    notify_message_id = None
    if reason_text:
        try:
            async with Bot(settings.bot_token) as bot:
                sent = await bot.send_message(chat_id=telegram_id, text=reason_text)
            notify_status = "sent"
            notify_message_id = getattr(sent, "message_id", None)
            repo.log_chat_message(
                telegram_id,
                direction="outbound",
                event_type="balance_adjust",
                content=reason_text,
                source="admin",
                metadata={"message_id": notify_message_id, "amount_vnd": int(amount_vnd)},
            )
        except Exception:
            # Balance adjustment has already committed; notification is best-effort
            # and must never roll back or duplicate the money operation.
            notify_status = "failed"

    repo.audit(
        "customer.balance_adjust",
        f"Điều chỉnh {amount_vnd}đ; số dư {result['before']} → {result['after']}",
        entity_type="customer",
        entity_id=str(telegram_id),
        metadata={
            **result,
            "reason": reason_text,
            "request_id": request_id,
            "notification": notify_status,
            "notification_message_id": notify_message_id,
        },
        ip_address=client_ip(request),
    )

    direction = "cộng" if int(amount_vnd) > 0 else "trừ"
    notice = f"Đã {direction} {_fmt_vnd(abs(int(amount_vnd)))}. Số dư mới: {_fmt_vnd(result['after'])}."
    if reason_text and notify_status == "sent":
        notice += " Đã gửi nội dung lý do cho user."
    elif reason_text and notify_status == "failed":
        notice += " Số dư đã cập nhật nhưng không gửi được tin Telegram cho user."
    return _go(target, notice)


@router.post("/admin/customers/{telegram_id}/meta")
async def customer_meta(request: Request, telegram_id: int, note: str = Form(""), tags: str = Form(""), is_blocked: str | None = Form(None), risk_level: str = Form("normal")):
    repo.save_customer_meta(telegram_id,note=note,tags=tags,is_blocked=is_blocked is not None,risk_level=risk_level)
    repo.audit("customer.meta_update","Cập nhật hồ sơ vận hành khách hàng",entity_type="customer",entity_id=str(telegram_id),metadata={"tags":tags,"blocked":is_blocked is not None,"risk":risk_level},ip_address=client_ip(request))
    return _go(f"/admin/customers/{telegram_id}","Đã cập nhật hồ sơ khách hàng.")


@router.post("/admin/customers/{telegram_id}/message")
async def customer_message(request: Request, telegram_id: int, message: str = Form(...)):
    text=str(message or "").strip()
    if not text: return _go(f"/admin/customers/{telegram_id}","Nội dung tin nhắn đang trống.",error=True)
    try:
        async with Bot(settings.bot_token) as bot:
            message = await bot.send_message(chat_id=telegram_id,text=text)
    except Exception as exc:
        return _go(f"/admin/customers/{telegram_id}",f"Không gửi được tin: {exc}",error=True)
    repo.log_chat_message(
        telegram_id,
        direction="outbound",
        event_type="text",
        content=text,
        source="admin",
        metadata={"message_id": getattr(message, "message_id", None)},
    )
    repo.audit("customer.message","Gửi tin nhắn trực tiếp cho khách",entity_type="customer",entity_id=str(telegram_id),ip_address=client_ip(request))
    return _go(f"/admin/customers/{telegram_id}","Đã gửi tin nhắn.")


@router.get("/admin/payments", response_class=HTMLResponse)
async def payments(request: Request, q: str = "", status: str = "", page: int = 1) -> HTMLResponse:
    data=repo.list_payments(status=status,search=q,page=page)
    return templates.TemplateResponse(
        request=request,
        name="admin/payments.html",
        context=_base_context(
            request,
            active="payments",
            title="Nạp tiền & đối soát",
            data=data,
            filters={"q":q,"status":status},
            sepay_sync_ready=bool(settings.sepay_api_token),
            sepay_sync_hours=settings.sepay_reconcile_hours,
            auto_approve_enabled=repo.sepay_auto_approve_enabled(),
        ),
    )


@router.get("/admin/payments/approvals", response_class=HTMLResponse)
async def payment_approvals(request: Request, q: str = "", page: int = 1) -> HTMLResponse:
    data = repo.list_topup_approval_queue(search=q, page=page)
    return templates.TemplateResponse(
        request=request,
        name="admin/payment_approvals.html",
        context=_base_context(
            request,
            active="payments",
            title="Duyệt nạp",
            data=data,
            filters={"q": q},
            auto_approve_enabled=repo.sepay_auto_approve_enabled(),
            sepay_sync_ready=bool(settings.sepay_api_token),
        ),
    )


@router.post("/admin/payments/auto-approval")
async def payment_auto_approval_toggle(
    request: Request,
    enabled: int = Form(...),
    return_to: str = Form("/admin/payments/approvals"),
):
    new_value = bool(int(enabled))
    repo.set_sepay_auto_approve(new_value)
    repo.audit(
        "payment.auto_approval_toggle",
        "Bật auto duyệt nạp" if new_value else "Tắt auto duyệt nạp",
        entity_type="payment",
        entity_id="sepay_auto_approve",
        metadata={"enabled": new_value},
        ip_address=client_ip(request),
    )
    allowed_returns = {"/admin/payments", "/admin/payments/approvals"}
    destination = return_to if return_to in allowed_returns else "/admin/payments/approvals"
    message = (
        "Đã bật auto duyệt nạp. Giao dịch SePay hợp lệ mới sẽ được cộng ví tự động. Hàng chờ hiện tại vẫn duyệt thủ công."
        if new_value
        else "Đã tắt auto duyệt nạp. Giao dịch SePay hợp lệ mới sẽ chuyển vào hàng chờ duyệt."
    )
    return _go(destination, message)


@router.post("/admin/payments/approvals/approve")
async def payment_approval_submit(request: Request, transaction_id: str = Form(...)):
    try:
        result = approve_sepay_payment(transaction_id)
    except ValueError as exc:
        return _go("/admin/payments/approvals", str(exc), error=True)

    if result.get("duplicate"):
        return _go("/admin/payments/approvals", "Giao dịch này đã được duyệt trước đó; hệ thống không cộng lần hai.")

    await notify_topup_success(result)
    repo.audit(
        "payment.approve",
        f"Duyệt nạp {_fmt_vnd(result['amount_vnd'])} cho user {result['telegram_id']}",
        entity_type="payment",
        entity_id=str(result.get("sepay_transaction_id") or transaction_id),
        metadata=result,
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/payments/approvals",
        f"Đã duyệt {_fmt_vnd(result['amount_vnd'])}. Số dư mới: {_fmt_vnd(result['new_balance'])}.",
    )


@router.post("/admin/payments/approvals/manual")
async def payment_manual_approval_submit(
    request: Request,
    request_code: str = Form(...),
    verified: int = Form(...),
    note: str = Form(""),
):
    if int(verified) != 1:
        return _go("/admin/payments/approvals", "Bạn phải xác nhận đã kiểm tra giao dịch ngân hàng trước khi duyệt thủ công.", error=True)
    try:
        result = mark_topup_paid(
            request_code,
            approval_source="manual_verified",
            note=note or "Admin xác nhận đã kiểm tra giao dịch ngân hàng thủ công",
        )
    except ValueError as exc:
        return _go("/admin/payments/approvals", str(exc), error=True)

    await notify_topup_success(result)
    repo.audit(
        "payment.manual_approve",
        f"Duyệt thủ công {_fmt_vnd(result['amount_vnd'])} cho user {result['telegram_id']}",
        entity_type="payment",
        entity_id=str(result.get("request_code") or request_code),
        metadata={**result, "manual_verified": True, "note": note},
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/payments/approvals",
        f"Đã duyệt thủ công {_fmt_vnd(result['amount_vnd'])}. Số dư mới: {_fmt_vnd(result['new_balance'])}.",
    )


@router.post("/admin/payments/reconcile")
async def payments_reconcile(request: Request, return_to: str = Form("/admin/payments")):
    if not settings.sepay_api_token:
        return _go(
            "/admin/payments",
            "Chưa cấu hình SEPAY_API_TOKEN. Webhook key và API Token là hai thông tin khác nhau.",
            error=True,
        )
    try:
        result = await reconcile_sepay_transactions(
            hours=settings.sepay_reconcile_hours,
            notify_callback=notify_topup_success,
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        repo.audit(
            "payment.reconcile_failed",
            f"Đối soát SePay thất bại: {exc}",
            entity_type="payment",
            entity_id="sepay",
            ip_address=client_ip(request),
        )
        destination = return_to if return_to in {"/admin/payments", "/admin/payments/approvals"} else "/admin/payments"
        return _go(destination, f"Không đồng bộ được SePay: {exc}", error=True)

    repo.audit(
        "payment.reconcile",
        f"Đối soát SePay: quét {result['scanned']}, khớp {result['matched']}, chờ duyệt {result['pending_approval']}, trùng {result['duplicate']}",
        entity_type="payment",
        entity_id="sepay",
        metadata={k:v for k,v in result.items() if k != "credited_items"},
        ip_address=client_ip(request),
    )
    notice = (
        f"Đồng bộ SePay xong: quét {result['scanned']} giao dịch, "
        f"khớp {result['matched']}, tự duyệt {result['credited']}, "
        f"đưa vào chờ duyệt {result['pending_approval']}, "
        f"đã có {result['duplicate']}, sai tiền {result['amount_mismatch']}."
    )
    destination = return_to if return_to in {"/admin/payments", "/admin/payments/approvals"} else "/admin/payments"
    return _go(destination, notice)


@router.get("/admin/marketing", response_class=HTMLResponse)
async def marketing(request: Request) -> HTMLResponse:
    data=repo.marketing_overview()
    return templates.TemplateResponse(request=request,name="admin/marketing.html",context=_base_context(request,active="marketing",title="Marketing Automation",data=data))



@router.get("/admin/connect-telegram", response_class=HTMLResponse)
async def connect_telegram_page(request: Request) -> HTMLResponse:
    config = repo.manager_bot_config(include_token=False)
    runtime = manager_bot_service.status()
    return templates.TemplateResponse(
        request=request,
        name="admin/connect_telegram.html",
        context=_base_context(
            request,
            active="telegram_manager",
            title="Connect Telegram",
            config=config,
            runtime=runtime,
        ),
    )


@router.post("/admin/connect-telegram/save")
async def connect_telegram_save(
    request: Request,
    bot_token: str = Form(""),
    admin_telegram_id: int = Form(...),
    enabled: str | None = Form(None),
    alerts_enabled: str | None = Form(None),
):
    admin_id = int(admin_telegram_id or 0)
    if admin_id <= 0:
        return _go("/admin/connect-telegram", "Admin Telegram ID phải là số dương.", error=True)
    current = repo.manager_bot_config(include_token=True)
    token = str(bot_token or "").strip() or str(current.get("token") or "")
    if not token:
        return _go("/admin/connect-telegram", "Hãy nhập token của bot quản lý.", error=True)
    try:
        check = await manager_bot_service.test_connection(token, admin_id, send_test=False)
    except Exception as exc:
        return _go("/admin/connect-telegram", f"Không xác minh được bot: {exc}", error=True)
    repo.save_manager_bot_config(
        token=str(bot_token or "").strip() or None,
        admin_id=admin_id,
        enabled=enabled is not None,
        alerts_enabled=alerts_enabled is not None,
    )
    repo.audit(
        "manager_bot.config_update",
        f"Cập nhật Telegram Manager @{check.get('username') or 'bot'}",
        entity_type="setting",
        entity_id="manager_bot",
        metadata={
            "admin_id": admin_id,
            "enabled": enabled is not None,
            "alerts_enabled": alerts_enabled is not None,
            "token_changed": bool(str(bot_token or "").strip()),
        },
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/connect-telegram",
        f"Đã lưu @{check.get('username') or 'Manager Bot'}. Worker sẽ tự kết nối trong vài giây.",
    )


@router.post("/admin/connect-telegram/test")
async def connect_telegram_test(request: Request):
    config = repo.manager_bot_config(include_token=True)
    if not config.get("configured"):
        return _go("/admin/connect-telegram", "Chưa cấu hình token và Admin Telegram ID.", error=True)
    try:
        check = await manager_bot_service.test_connection(
            str(config.get("token") or ""),
            int(config.get("admin_id") or 0),
            send_test=True,
        )
    except Exception as exc:
        return _go("/admin/connect-telegram", f"Test Telegram thất bại: {exc}", error=True)
    return _go(
        "/admin/connect-telegram",
        f"Kết nối @{check.get('username') or 'Manager Bot'} thành công và đã gửi tin test tới admin.",
    )


@router.post("/admin/connect-telegram/toggle")
async def connect_telegram_toggle(request: Request, enabled: int = Form(...)):
    config = repo.manager_bot_config(include_token=False)
    value = bool(int(enabled))
    if value and not config.get("configured"):
        return _go("/admin/connect-telegram", "Hãy lưu token và Admin Telegram ID trước khi bật.", error=True)
    repo.set_manager_bot_enabled(value)
    repo.audit(
        "manager_bot.toggle",
        "Bật Telegram Manager" if value else "Tắt Telegram Manager",
        entity_type="setting",
        entity_id="manager_bot",
        metadata={"enabled": value},
        ip_address=client_ip(request),
    )
    return _go("/admin/connect-telegram", "Đã bật Telegram Manager." if value else "Đã tắt Telegram Manager.")


@router.get("/admin/system", response_class=HTMLResponse)
async def system(request: Request, live: int = 0) -> HTMLResponse:
    checks={
        "database":{"ok":True,"detail":str(settings.database_path)},
        "telegram":{"ok":bool(settings.bot_token),"detail":"Đã cấu hình token" if settings.bot_token else "Thiếu token"},
        "taikhoan":{"ok":None,"detail":"Chưa chạy kiểm tra"},
        "datammo":{"ok":None,"detail":"Chưa chạy kiểm tra"},
        "canboso":{"ok":None,"detail":"Chưa chạy kiểm tra"},
        "sepay":{"ok":bool(settings.sepay_api_key),"detail":"Webhook đã có API key" if settings.sepay_api_key else "Thiếu SEPAY_API_KEY"},
    }
    if live:
        try:
            async with Bot(settings.bot_token) as bot:
                me=await bot.get_me(); checks["telegram"]={"ok":True,"detail":f"@{me.username or me.first_name}"}
        except Exception as exc: checks["telegram"]={"ok":False,"detail":str(exc)}
        if settings.taikhoan_api_key:
            try:
                balance=await taikhoan_service.get_balance(); checks["taikhoan"]={"ok":True,"detail":json.dumps(balance,ensure_ascii=False)[:180]}
            except Exception as exc: checks["taikhoan"]={"ok":False,"detail":str(exc)}
        else: checks["taikhoan"]={"ok":False,"detail":"Chưa cấu hình"}
        if settings.datammo_configured:
            try:
                profile=await datammo_service.get_profile(); checks["datammo"]={"ok":True,"detail":json.dumps(profile,ensure_ascii=False)[:180]}
            except Exception as exc: checks["datammo"]={"ok":False,"detail":str(exc)}
        else: checks["datammo"]={"ok":False,"detail":"Chưa cấu hình"}
        if settings.canboso_configured:
            try:
                balance=await canboso_service.get_balance(); checks["canboso"]={"ok":True,"detail":json.dumps(balance,ensure_ascii=False)[:180]}
            except Exception as exc: checks["canboso"]={"ok":False,"detail":str(exc)}
        else: checks["canboso"]={"ok":False,"detail":"Chưa cấu hình"}
    audits=repo.list_audit_logs(60)
    return templates.TemplateResponse(
        request=request,
        name="admin/system.html",
        context=_base_context(
            request,
            active="system",
            title="Hệ thống & an toàn",
            checks=checks,
            audits=audits,
            live=bool(live),
            provider_status=catalog_service.provider_status,
            guard=repo.profit_guard_settings(),
            chat_retention=repo.chat_retention_settings(),
            membership_gate=membership_gate_config(),
        ),
    )


@router.post("/admin/system/membership-gate")
async def update_membership_gate(
    request: Request,
    enabled: str | None = Form(None),
    chat_ref: str = Form(""),
    join_url: str = Form(""),
    label: str = Form(""),
):
    enabled_value = enabled is not None

    try:
        clean_ref = normalize_chat_ref(chat_ref) if str(chat_ref or "").strip() else ""
        clean_url = normalize_join_url(join_url, chat_ref=clean_ref)
    except ValueError as exc:
        return _go("/admin/system", str(exc), error=True)

    clean_label = " ".join(str(label or "").split()).strip()
    resolved_chat_id = ""
    resolved_title = ""

    if enabled_value:
        if not clean_ref:
            return _go("/admin/system", "Hãy nhập kênh/nhóm cần tham gia.", error=True)
        if not clean_url:
            return _go(
                "/admin/system",
                "Kênh/nhóm riêng cần có Link tham gia. Hãy dán link mời Telegram.",
                error=True,
            )
        try:
            async with Bot(settings.bot_token) as bot:
                verified = await verify_membership_chat(bot, clean_ref)
        except ValueError as exc:
            return _go("/admin/system", str(exc), error=True)

        resolved_chat_id = str(verified["chat_id"])
        resolved_title = str(verified.get("title") or "").strip()
        if not clean_label:
            clean_label = resolved_title or clean_ref
    else:
        current = membership_gate_config()
        resolved_chat_id = str(current.get("chat_id") or "")
        if not clean_label:
            clean_label = str(current.get("label") or "").strip()

    repo.set_setting("membership_gate_enabled", "1" if enabled_value else "0")
    repo.set_setting("membership_gate_chat_ref", clean_ref)
    repo.set_setting("membership_gate_chat_id", resolved_chat_id)
    repo.set_setting("membership_gate_join_url", clean_url)
    repo.set_setting("membership_gate_label", clean_label)

    repo.audit(
        "membership_gate.update",
        (
            f"{'Bật' if enabled_value else 'Tắt'} yêu cầu tham gia Telegram"
            + (f" · {clean_label or clean_ref}" if (clean_label or clean_ref) else "")
        ),
        entity_type="setting",
        entity_id="membership_gate",
        metadata={
            "enabled": enabled_value,
            "chat_ref": clean_ref,
            "chat_id": resolved_chat_id,
            "join_url": clean_url,
            "label": clean_label,
            "verified_title": resolved_title,
        },
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/system",
        "Đã bật yêu cầu tham gia Telegram và xác minh quyền Admin của bot."
        if enabled_value
        else "Đã tắt yêu cầu tham gia Telegram.",
    )


@router.post("/admin/system/chat-retention")
async def update_chat_retention(request: Request, limit_per_user: int = Form(...)):
    cfg = repo.chat_retention_settings()
    if int(limit_per_user) < cfg["min"] or int(limit_per_user) > cfg["max"]:
        return _go(
            "/admin/system",
            f"Giới hạn phải từ {cfg['min']} đến {cfg['max']} bản ghi mỗi khách.",
            error=True,
        )
    safe_limit, deleted = repo.set_chat_retention_limit(int(limit_per_user))
    repo.audit(
        "chat_retention.update",
        f"Giữ tối đa {safe_limit} bản ghi chat/khách; đã dọn {deleted} bản ghi cũ",
        entity_type="setting",
        entity_id="chat_log_limit_per_user",
        ip_address=client_ip(request),
    )
    return _go(
        "/admin/system",
        f"Đã đặt {safe_limit} bản ghi/khách và xóa {deleted} bản ghi cũ vượt giới hạn.",
    )


@router.post("/admin/system/backup")
async def backup_database(request: Request):
    source=Path(settings.database_path)
    if not source.exists(): return _go("/admin/system","Chưa có database để sao lưu.",error=True)
    backup_dir=Path(PROJECT_DIR)/"data"/"backups"; backup_dir.mkdir(parents=True,exist_ok=True)
    target=backup_dir/f"shop-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    source_conn = sqlite3.connect(source)
    target_conn = sqlite3.connect(target)
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()
    repo.audit("system.backup",f"Tạo bản sao lưu {target.name}",entity_type="database",entity_id=target.name,ip_address=client_ip(request))
    return FileResponse(path=target,filename=target.name,media_type="application/octet-stream")


@router.post("/admin/system/change-password")
async def change_password(request: Request, current_password: str = Form(...), new_password: str = Form(...), new_password_confirm: str = Form(...)):
    if not verify_password(current_password): return _go("/admin/system","Mật khẩu hiện tại không đúng.",error=True)
    if new_password != new_password_confirm: return _go("/admin/system","Mật khẩu xác nhận không khớp.",error=True)
    try: set_admin_password(new_password)
    except ValueError as exc: return _go("/admin/system",str(exc),error=True)
    repo.audit("admin.password_change","Đã đổi mật khẩu quản trị và vô hiệu hóa session cũ",ip_address=client_ip(request))
    response = RedirectResponse("/login?notice=" + quote("Đã đổi mật khẩu. Hãy đăng nhập lại."), status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
