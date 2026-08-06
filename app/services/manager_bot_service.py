from __future__ import annotations

import asyncio
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.admin import repository as admin_repo
from app.config import settings
from app.database import (
    approve_sepay_payment,
    connection,
    create_broadcast_log,
    list_all_users,
    log_broadcast_target,
)
from app.services.catalog_service import catalog_service
from app.services.sepay_reconcile import notify_topup_success
from pricing import get_product_pricing, set_product_pricing


_VND_RE = re.compile(r"[^0-9]")


def _fmt_vnd(value: Any) -> str:
    try:
        amount = int(value or 0)
    except (TypeError, ValueError):
        amount = 0
    sign = "-" if amount < 0 else ""
    return sign + f"{abs(amount):,}".replace(",", ".") + "đ"


def _parse_vnd(value: str) -> int:
    digits = _VND_RE.sub("", str(value or ""))
    if not digits:
        raise ValueError("Số tiền không hợp lệ.")
    amount = int(digits)
    if amount <= 0:
        raise ValueError("Số tiền phải lớn hơn 0.")
    return amount


def _short(text: str, limit: int = 70) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: max(1, limit - 1)] + "…"


@dataclass
class RuntimeState:
    running: bool = False
    connected: bool = False
    bot_username: str = ""
    last_error: str = ""
    last_update_at: float = 0.0
    last_config_fingerprint: str = ""


class ManagerBotService:
    """Dedicated Telegram management bot driven by SmartOps settings.

    The service intentionally uses Telegram Bot API directly instead of a second
    python-telegram-bot Application. This allows token/admin changes from the web
    UI without restarting the customer-facing bot process.
    """

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._state = RuntimeState()
        self._offset = 0
        self._pending_input: dict[int, dict[str, Any]] = {}
        self._actions: dict[str, dict[str, Any]] = {}
        self._last_alert_signature: tuple[int, int, int, int] | None = None
        self._last_alert_check = 0.0

    def status(self) -> dict[str, Any]:
        cfg = admin_repo.manager_bot_config(include_token=False)
        return {
            "running": self._state.running,
            "connected": self._state.connected,
            "bot_username": self._state.bot_username,
            "last_error": self._state.last_error,
            "last_update_at": self._state.last_update_at,
            "enabled": cfg["enabled"],
            "alerts_enabled": cfg["alerts_enabled"],
            "configured": cfg["configured"],
        }

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="smartops-manager-bot")

    async def stop(self) -> None:
        self._stop.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._state.running = False
        self._state.connected = False

    async def test_connection(self, token: str, admin_id: int, *, send_test: bool = True) -> dict[str, Any]:
        token = str(token or "").strip()
        if not token:
            raise ValueError("Chưa có token bot quản lý.")
        if int(admin_id or 0) <= 0:
            raise ValueError("Admin Telegram ID phải là số dương.")
        async with httpx.AsyncClient(timeout=12) as client:
            me = await self._api(client, token, "getMe")
            username = str(me.get("username") or me.get("first_name") or "Manager Bot")
            message_sent = False
            if send_test:
                try:
                    await self._api(
                        client,
                        token,
                        "sendMessage",
                        chat_id=int(admin_id),
                        text=(
                            "✅ SmartOps Manager đã kết nối.\n\n"
                            "Gửi /start hoặc /menu để mở trung tâm điều khiển."
                        ),
                    )
                    message_sent = True
                except Exception as exc:
                    raise ValueError(
                        f"Token hợp lệ (@{username}) nhưng chưa gửi được tới Admin ID. "
                        "Hãy mở bot này trên Telegram, bấm Start rồi thử lại. "
                        f"Chi tiết: {exc}"
                    ) from exc
        return {"username": username, "message_sent": message_sent}

    async def _api(self, client: httpx.AsyncClient, token: str, method: str, **payload: Any) -> Any:
        url = f"https://api.telegram.org/bot{token}/{method}"
        response = await client.post(url, json=payload)
        try:
            data = response.json()
        except Exception as exc:
            raise RuntimeError(f"Telegram trả dữ liệu không hợp lệ ({response.status_code}).") from exc
        if not response.is_success or not data.get("ok"):
            description = str(data.get("description") or f"HTTP {response.status_code}")
            raise RuntimeError(description)
        return data.get("result")

    async def _send(self, client: httpx.AsyncClient, token: str, admin_id: int, text: str, *, keyboard: list[list[dict[str, str]]] | None = None) -> Any:
        payload: dict[str, Any] = {
            "chat_id": int(admin_id),
            "text": str(text)[:4096],
            "disable_web_page_preview": True,
        }
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        return await self._api(client, token, "sendMessage", **payload)

    async def _edit(self, client: httpx.AsyncClient, token: str, chat_id: int, message_id: int, text: str, *, keyboard: list[list[dict[str, str]]] | None = None) -> None:
        payload: dict[str, Any] = {
            "chat_id": int(chat_id),
            "message_id": int(message_id),
            "text": str(text)[:4096],
            "disable_web_page_preview": True,
        }
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        try:
            await self._api(client, token, "editMessageText", **payload)
        except RuntimeError as exc:
            if "message is not modified" not in str(exc).lower():
                raise

    def _action_token(self, payload: dict[str, Any], ttl: int = 900) -> str:
        token = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:10]
        self._actions[token] = {**payload, "expires": time.time() + ttl}
        if len(self._actions) > 300:
            now = time.time()
            self._actions = {k: v for k, v in self._actions.items() if float(v.get("expires", 0)) > now}
        return token

    def _resolve_action(self, token: str) -> dict[str, Any] | None:
        action = self._actions.get(str(token or ""))
        if not action or float(action.get("expires", 0)) < time.time():
            self._actions.pop(str(token or ""), None)
            return None
        return action

    async def _set_commands(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        commands = [
            {"command": "menu", "description": "Mở trung tâm điều khiển"},
            {"command": "duyet", "description": "Duyệt các giao dịch nạp đang chờ"},
            {"command": "loi", "description": "Xem lỗi và điểm cần xử lý"},
            {"command": "sanpham", "description": "Tìm sản phẩm, kho và giá"},
            {"command": "setgia", "description": "Đặt giá bán thủ công"},
            {"command": "setlai", "description": "Đặt lãi cố định"},
            {"command": "smartgia", "description": "Trả sản phẩm về Smart Auto"},
            {"command": "quangcao", "description": "Soạn broadcast tới khách hàng"},
            {"command": "autonap", "description": "Bật/tắt auto duyệt nạp"},
            {"command": "alert", "description": "Bật/tắt cảnh báo vận hành"},
            {"command": "status", "description": "Xem trạng thái SmartOps"},
        ]
        await self._api(client, token, "setMyCommands", commands=commands, scope={"type": "chat", "chat_id": int(admin_id)})

    async def _run(self) -> None:
        self._state.running = True
        async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=10.0)) as client:
            while not self._stop.is_set():
                cfg = admin_repo.manager_bot_config(include_token=True)
                if not cfg["enabled"] or not cfg["configured"]:
                    self._state.connected = False
                    self._state.bot_username = ""
                    await asyncio.sleep(3)
                    continue

                token = str(cfg["token"])
                admin_id = int(cfg["admin_id"])
                fingerprint = f"{token[-10:]}:{admin_id}"
                if fingerprint != self._state.last_config_fingerprint:
                    self._offset = 0
                    self._last_alert_signature = None
                    try:
                        me = await self._api(client, token, "getMe")
                        await self._api(client, token, "deleteWebhook", drop_pending_updates=True)
                        await self._set_commands(client, token, admin_id)
                        self._state.connected = True
                        self._state.bot_username = str(me.get("username") or me.get("first_name") or "")
                        self._state.last_error = ""
                        self._state.last_config_fingerprint = fingerprint
                    except Exception as exc:
                        self._state.connected = False
                        self._state.last_error = str(exc)
                        await asyncio.sleep(5)
                        continue

                try:
                    updates = await self._api(
                        client,
                        token,
                        "getUpdates",
                        offset=self._offset,
                        timeout=10,
                        allowed_updates=["message", "callback_query"],
                    )
                    self._state.connected = True
                    self._state.last_error = ""
                    for update in updates or []:
                        self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
                        await self._handle_update(client, token, admin_id, update)
                        self._state.last_update_at = time.time()
                    await self._maybe_send_alerts(client, token, admin_id, cfg)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._state.connected = False
                    self._state.last_error = str(exc)
                    await asyncio.sleep(3)
        self._state.running = False
        self._state.connected = False

    async def _handle_update(self, client: httpx.AsyncClient, token: str, admin_id: int, update: dict[str, Any]) -> None:
        callback = update.get("callback_query") or None
        if callback:
            sender_id = int((callback.get("from") or {}).get("id") or 0)
            if sender_id != admin_id:
                return
            await self._handle_callback(client, token, admin_id, callback)
            return

        message = update.get("message") or {}
        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        sender_id = int(sender.get("id") or 0)
        if sender_id != admin_id or str(chat.get("type") or "") != "private":
            return
        text = str(message.get("text") or "").strip()
        if not text:
            return

        if not text.startswith("/") and admin_id in self._pending_input:
            await self._handle_pending_input(client, token, admin_id, text)
            return

        command, _, args = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        args = args.strip()
        # Any explicit command cancels a previous one-message input flow.
        self._pending_input.pop(admin_id, None)

        handlers = {
            "/start": self._cmd_menu,
            "/menu": self._cmd_menu,
            "/duyet": self._cmd_approvals,
            "/nap": self._cmd_approvals,
            "/loi": self._cmd_errors,
            "/status": self._cmd_status,
            "/help": self._cmd_help,
        }
        handler = handlers.get(command)
        if handler:
            await handler(client, token, admin_id)
            return
        if command in {"/sanpham", "/gia"}:
            await self._cmd_products(client, token, admin_id, args)
            return
        if command == "/setgia":
            await self._cmd_set_price(client, token, admin_id, args, mode="manual")
            return
        if command == "/setlai":
            await self._cmd_set_price(client, token, admin_id, args, mode="fixed_profit")
            return
        if command == "/smartgia":
            await self._cmd_smart_price(client, token, admin_id, args)
            return
        if command in {"/quangcao", "/broadcast"}:
            await self._cmd_broadcast(client, token, admin_id, args)
            return
        if command == "/autonap":
            await self._cmd_auto_topup(client, token, admin_id, args)
            return
        if command == "/alert":
            await self._cmd_alert(client, token, admin_id, args)
            return
        await self._send(client, token, admin_id, "Lệnh chưa được nhận diện. Gửi /menu để mở bảng điều khiển.")

    async def _cmd_menu(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        metrics = admin_repo.dashboard_metrics()
        pending = admin_repo.list_pending_topup_approvals(page=1, per_page=10)["total"]
        auto = admin_repo.sepay_auto_approve_enabled()
        cfg = admin_repo.manager_bot_config(include_token=False)
        text = (
            "🧭 SmartOps Manager\n\n"
            f"• Duyệt nạp chờ: {pending}\n"
            f"• Đơn lỗi hôm nay: {metrics['orders_failed_today']}\n"
            f"• Sản phẩm lỗ: {metrics['loss_products']}\n"
            f"• Auto duyệt nạp: {'ON' if auto else 'OFF'}\n"
            f"• Cảnh báo tự động: {'ON' if cfg['alerts_enabled'] else 'OFF'}\n\n"
            "Chọn tác vụ bên dưới hoặc dùng command."
        )
        keyboard = [
            [{"text": f"✅ Duyệt nạp ({pending})", "callback_data": "mgr:approvals"}, {"text": "⚠️ Cần xử lý", "callback_data": "mgr:errors"}],
            [{"text": "📦 Sản phẩm / Giá", "callback_data": "mgr:product_help"}, {"text": "📣 Quảng cáo", "callback_data": "mgr:broadcast_help"}],
            [{"text": f"⚡ Auto nạp {'ON' if auto else 'OFF'}", "callback_data": "mgr:auto_toggle"}, {"text": "📊 Trạng thái", "callback_data": "mgr:status"}],
            [{"text": "⌨️ Danh sách command", "callback_data": "mgr:help"}],
        ]
        await self._send(client, token, admin_id, text, keyboard=keyboard)

    async def _cmd_approvals(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        data = admin_repo.list_pending_topup_approvals(page=1, per_page=8)
        if not data["items"]:
            await self._send(client, token, admin_id, "✅ Không có giao dịch nạp nào đang chờ duyệt.")
            return
        lines = [f"💳 Duyệt nạp · {data['total']} giao dịch", ""]
        keyboard: list[list[dict[str, str]]] = []
        for item in data["items"]:
            name = item.get("full_name") or item.get("telegram_id")
            lines.append(f"• {_fmt_vnd(item['amount_vnd'])} · {_short(name, 24)} · {item.get('request_code') or '—'}")
            action = self._action_token({"type": "approve_topup", "transaction_id": str(item["sepay_transaction_id"])})
            keyboard.append([{"text": f"Duyệt {_fmt_vnd(item['amount_vnd'])} · {_short(str(name), 18)}", "callback_data": f"mgr:do:{action}"}])
        keyboard.append([{"text": "↻ Làm mới", "callback_data": "mgr:approvals"}, {"text": "← Menu", "callback_data": "mgr:menu"}])
        await self._send(client, token, admin_id, "\n".join(lines), keyboard=keyboard)

    async def _cmd_errors(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        metrics = admin_repo.dashboard_metrics()
        text = (
            "⚠️ SmartOps · Cần xử lý\n\n"
            f"• Đơn lỗi hôm nay: {metrics['orders_failed_today']}\n"
            f"• Đơn đang xử lý: {metrics['orders_pending']}\n"
            f"• Giao dịch cần đối soát/duyệt: {metrics['payment_attention']}\n"
            f"• Sản phẩm bán dưới vốn: {metrics['loss_products']}\n"
            f"• Sản phẩm biên lãi thấp: {metrics['low_margin_products']}\n"
        )
        keyboard = [[{"text": "✅ Mở duyệt nạp", "callback_data": "mgr:approvals"}, {"text": "← Menu", "callback_data": "mgr:menu"}]]
        await self._send(client, token, admin_id, text, keyboard=keyboard)

    async def _cmd_status(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        metrics = admin_repo.dashboard_metrics()
        providers = catalog_service.provider_status
        provider_lines = []
        for provider in providers.values():
            icon = "🟢" if provider.get("ok") else ("🟡" if provider.get("configured") else "⚪")
            provider_lines.append(f"{icon} {provider.get('label')}: {provider.get('count', 0)} SP")
        text = (
            "📊 SmartOps Status\n\n"
            + "\n".join(provider_lines)
            + "\n\n"
            f"Doanh thu hôm nay: {_fmt_vnd(metrics['revenue_today'])}\n"
            f"Lợi nhuận ước tính: {_fmt_vnd(metrics['profit_today'])}\n"
            f"Đơn hôm nay: {metrics['orders_today']}\n"
            f"Khách hàng: {metrics['users_total']}\n"
            f"Tiền nạp hôm nay: {_fmt_vnd(metrics['topup_today'])}"
        )
        await self._send(client, token, admin_id, text, keyboard=[[{"text": "← Menu", "callback_data": "mgr:menu"}]])

    async def _cmd_help(self, client: httpx.AsyncClient, token: str, admin_id: int) -> None:
        text = (
            "⌨️ SmartOps Manager Commands\n\n"
            "/menu — trung tâm điều khiển\n"
            "/duyet — danh sách nạp đang chờ\n"
            "/loi — lỗi và điểm cần xử lý\n"
            "/sanpham <từ khóa> — tìm sản phẩm\n"
            "/setgia <id> <giá> — đặt giá bán thủ công\n"
            "/setlai <id> <lãi> — đặt lãi cố định\n"
            "/smartgia <id> — trả về Smart Auto\n"
            "/quangcao <nội dung> — broadcast có bước xác nhận\n"
            "/autonap on|off — auto duyệt nạp\n"
            "/alert on|off — cảnh báo tự động\n"
            "/status — trạng thái vận hành\n\n"
            "Mẹo: /sanpham chatgpt → chọn “Set giá” → gửi số tiền mới."
        )
        await self._send(client, token, admin_id, text, keyboard=[[{"text": "← Menu", "callback_data": "mgr:menu"}]])

    async def _cmd_products(self, client: httpx.AsyncClient, token: str, admin_id: int, query: str) -> None:
        if not query:
            await self._send(client, token, admin_id, "Dùng: /sanpham <tên hoặc ID>\nVí dụ: /sanpham chatgpt")
            return
        try:
            products = await catalog_service.get_products()
        except Exception as exc:
            await self._send(client, token, admin_id, f"❌ Không tải được catalog: {exc}")
            return
        q = query.casefold()
        matches = [p for p in products if q in str(p.get("name", "")).casefold() or q in str(p.get("id", "")).casefold()][:6]
        if not matches:
            await self._send(client, token, admin_id, f"Không tìm thấy sản phẩm khớp “{query}”.")
            return
        lines = [f"📦 Kết quả “{query}”", ""]
        keyboard: list[list[dict[str, str]]] = []
        for product in matches:
            product_id = str(product["id"])
            pricing = get_product_pricing(product_id) or {}
            source = int(product.get("source_vnd") or pricing.get("source_price_vnd") or 0)
            sale = int(pricing.get("effective_price_vnd") or product.get("sale_price_vnd") or 0)
            profit = sale - source
            lines.append(
                f"• {_short(product.get('name', ''), 46)}\n"
                f"  ID: {product_id}\n"
                f"  Vốn {_fmt_vnd(source)} → Bán {_fmt_vnd(sale)} · Lãi {_fmt_vnd(profit)} · Kho {int(product.get('stock') or 0)}"
            )
            action = self._action_token({"type": "prompt_price", "product_id": product_id, "product_name": str(product.get("name") or product_id)})
            keyboard.append([{"text": f"Set giá · {_short(str(product.get('name') or product_id), 24)}", "callback_data": f"mgr:do:{action}"}])
        keyboard.append([{"text": "← Menu", "callback_data": "mgr:menu"}])
        await self._send(client, token, admin_id, "\n".join(lines), keyboard=keyboard)

    def _validate_price(self, product_id: str, sale: int) -> None:
        product = get_product_pricing(product_id)
        if not product:
            raise ValueError("Sản phẩm chưa có snapshot giá trong database.")
        source = int(product.get("source_price_vnd") or 0)
        ok, message = admin_repo.validate_profit_guard(source, sale)
        if not ok:
            raise ValueError(message)

    async def _cmd_set_price(self, client: httpx.AsyncClient, token: str, admin_id: int, args: str, *, mode: str) -> None:
        parts = args.split()
        if len(parts) < 2:
            syntax = "/setgia <product_id> <giá>" if mode == "manual" else "/setlai <product_id> <lãi>"
            await self._send(client, token, admin_id, f"Dùng: {syntax}")
            return
        product_id, raw = parts[0], parts[1]
        try:
            amount = _parse_vnd(raw)
            if mode == "manual":
                self._validate_price(product_id, amount)
            set_product_pricing(product_id, mode, amount)
            updated = get_product_pricing(product_id) or {}
            admin_repo.audit(
                "manager_bot.pricing_update",
                f"Manager Bot cập nhật {mode} cho {product_id}",
                entity_type="product", entity_id=product_id,
                metadata={"mode": mode, "value": amount, "source": "manager_bot"},
            )
            await self._send(client, token, admin_id, f"✅ Đã cập nhật. Giá bán hiện tại: {_fmt_vnd(updated.get('effective_price_vnd'))}")
        except Exception as exc:
            await self._send(client, token, admin_id, f"❌ Không cập nhật được: {exc}")

    async def _cmd_smart_price(self, client: httpx.AsyncClient, token: str, admin_id: int, product_id: str) -> None:
        product_id = str(product_id or "").strip()
        if not product_id:
            await self._send(client, token, admin_id, "Dùng: /smartgia <product_id>")
            return
        try:
            set_product_pricing(product_id, "smart_auto")
            updated = get_product_pricing(product_id) or {}
            admin_repo.audit("manager_bot.pricing_smart", "Manager Bot trả giá về Smart Auto", entity_type="product", entity_id=product_id, metadata={"source": "manager_bot"})
            await self._send(client, token, admin_id, f"✅ Đã bật Smart Auto. Giá bán: {_fmt_vnd(updated.get('effective_price_vnd'))}")
        except Exception as exc:
            await self._send(client, token, admin_id, f"❌ {exc}")

    async def _cmd_broadcast(self, client: httpx.AsyncClient, token: str, admin_id: int, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            await self._send(client, token, admin_id, "Dùng: /quangcao <nội dung>\nBot sẽ hiển thị preview và yêu cầu xác nhận trước khi gửi.")
            return
        if len(text) > 3500:
            await self._send(client, token, admin_id, "Nội dung quá dài. Giới hạn 3.500 ký tự.")
            return
        users = list_all_users()
        action = self._action_token({"type": "broadcast", "text": text}, ttl=600)
        preview = f"📣 Preview quảng cáo\n\n{text}\n\nNgười nhận dự kiến: {len(users)} user\nChỉ gửi khi bạn bấm XÁC NHẬN."
        keyboard = [[{"text": f"Gửi tới {len(users)} user", "callback_data": f"mgr:do:{action}"}, {"text": "Hủy", "callback_data": "mgr:menu"}]]
        await self._send(client, token, admin_id, preview, keyboard=keyboard)

    async def _cmd_auto_topup(self, client: httpx.AsyncClient, token: str, admin_id: int, arg: str) -> None:
        value = str(arg or "").strip().lower()
        if value not in {"on", "off"}:
            current = admin_repo.sepay_auto_approve_enabled()
            await self._send(client, token, admin_id, f"Auto duyệt nạp hiện {'ON' if current else 'OFF'}.\nDùng /autonap on hoặc /autonap off")
            return
        enabled = value == "on"
        admin_repo.set_sepay_auto_approve(enabled)
        admin_repo.audit("manager_bot.auto_topup", f"{'Bật' if enabled else 'Tắt'} auto duyệt nạp", entity_type="setting", entity_id="sepay_auto_approve", metadata={"source": "manager_bot"})
        await self._send(client, token, admin_id, f"✅ Auto duyệt nạp: {'ON' if enabled else 'OFF'}")

    async def _cmd_alert(self, client: httpx.AsyncClient, token: str, admin_id: int, arg: str) -> None:
        value = str(arg or "").strip().lower()
        if value not in {"on", "off"}:
            cfg = admin_repo.manager_bot_config(include_token=False)
            await self._send(client, token, admin_id, f"Cảnh báo tự động hiện {'ON' if cfg['alerts_enabled'] else 'OFF'}.\nDùng /alert on hoặc /alert off")
            return
        enabled = value == "on"
        admin_repo.set_manager_bot_alerts(enabled)
        admin_repo.audit("manager_bot.alert_toggle", f"{'Bật' if enabled else 'Tắt'} cảnh báo Telegram Manager", entity_type="setting", entity_id="manager_bot_alerts", metadata={"enabled": enabled, "source": "manager_bot"})
        self._last_alert_signature = None
        await self._send(client, token, admin_id, f"✅ Cảnh báo tự động: {'ON' if enabled else 'OFF'}")

    async def _handle_pending_input(self, client: httpx.AsyncClient, token: str, admin_id: int, text: str) -> None:
        state = self._pending_input.pop(admin_id, None)
        if not state:
            return
        if state.get("type") == "setprice":
            try:
                amount = _parse_vnd(text)
                product_id = str(state["product_id"])
                self._validate_price(product_id, amount)
                set_product_pricing(product_id, "manual", amount)
                admin_repo.audit("manager_bot.pricing_update", "Manager Bot đặt giá bán thủ công", entity_type="product", entity_id=product_id, metadata={"value": amount, "source": "manager_bot"})
                await self._send(client, token, admin_id, f"✅ {_short(state.get('product_name','Sản phẩm'), 45)}\nGiá bán mới: {_fmt_vnd(amount)}")
            except Exception as exc:
                await self._send(client, token, admin_id, f"❌ Không set được giá: {exc}")

    async def _handle_callback(self, client: httpx.AsyncClient, token: str, admin_id: int, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id") or "")
        data = str(callback.get("data") or "")
        message = callback.get("message") or {}
        chat_id = int((message.get("chat") or {}).get("id") or admin_id)
        message_id = int(message.get("message_id") or 0)
        try:
            await self._api(client, token, "answerCallbackQuery", callback_query_id=callback_id)
        except Exception:
            pass

        if data == "mgr:menu":
            await self._cmd_menu(client, token, admin_id); return
        if data == "mgr:approvals":
            await self._cmd_approvals(client, token, admin_id); return
        if data == "mgr:errors":
            await self._cmd_errors(client, token, admin_id); return
        if data == "mgr:status":
            await self._cmd_status(client, token, admin_id); return
        if data == "mgr:help":
            await self._cmd_help(client, token, admin_id); return
        if data == "mgr:product_help":
            await self._send(client, token, admin_id, "Tìm sản phẩm bằng:\n/sanpham chatgpt\n/gia capcut\n\nĐặt trực tiếp:\n/setgia <id> 85000\n/setlai <id> 5000\n/smartgia <id>")
            return
        if data == "mgr:broadcast_help":
            await self._send(client, token, admin_id, "Soạn quảng cáo:\n/quangcao Nội dung cần gửi\n\nHệ thống luôn hiện preview + nút xác nhận trước khi broadcast.")
            return
        if data == "mgr:auto_toggle":
            enabled = not admin_repo.sepay_auto_approve_enabled()
            admin_repo.set_sepay_auto_approve(enabled)
            admin_repo.audit("manager_bot.auto_topup", f"{'Bật' if enabled else 'Tắt'} auto duyệt nạp", entity_type="setting", entity_id="sepay_auto_approve", metadata={"enabled": enabled, "source": "manager_bot"})
            await self._send(client, token, admin_id, f"✅ Auto duyệt nạp: {'ON' if enabled else 'OFF'}")
            return
        if not data.startswith("mgr:do:"):
            return
        action_token = data.split(":", 2)[2]
        action = self._resolve_action(action_token)
        if not action:
            await self._send(client, token, admin_id, "Tác vụ đã hết hạn hoặc đã được xử lý. Hãy mở lại /menu.")
            return
        # Callback hành động là one-shot để chống double click, đặc biệt broadcast.
        self._actions.pop(action_token, None)
        kind = action.get("type")
        if kind == "approve_topup":
            try:
                result = approve_sepay_payment(str(action["transaction_id"]))
                if not result.get("duplicate"):
                    await notify_topup_success(result)
                admin_repo.audit("manager_bot.payment_approve", f"Duyệt nạp {_fmt_vnd(result.get('amount_vnd'))}", entity_type="payment", entity_id=str(result.get("sepay_transaction_id") or ""), metadata={"source": "manager_bot", **result})
                await self._send(client, token, admin_id, f"✅ Đã duyệt {_fmt_vnd(result.get('amount_vnd'))}. Số dư mới: {_fmt_vnd(result.get('new_balance'))}")
            except Exception as exc:
                await self._send(client, token, admin_id, f"❌ Duyệt nạp thất bại: {exc}")
            return
        if kind == "prompt_price":
            self._pending_input[admin_id] = {"type": "setprice", "product_id": action["product_id"], "product_name": action.get("product_name", "")}
            await self._send(client, token, admin_id, f"💰 Nhập giá bán mới cho:\n{_short(action.get('product_name',''), 60)}\n\nVí dụ: 85000\nGửi /menu để hủy luồng nhập.")
            return
        if kind == "broadcast":
            await self._execute_broadcast(client, token, admin_id, str(action.get("text") or ""))

    async def _execute_broadcast(self, client: httpx.AsyncClient, manager_token: str, admin_id: int, text: str) -> None:
        users = list_all_users()
        broadcast_id = create_broadcast_log(broadcast_type="manager", message_text=text, sent_total=0)
        sent = 0
        failed = 0
        async with httpx.AsyncClient(timeout=12) as customer_client:
            for user in users:
                user_id = int(user["telegram_id"])
                try:
                    url = f"https://api.telegram.org/bot{settings.bot_token}/sendMessage"
                    response = await customer_client.post(url, json={"chat_id": user_id, "text": text, "disable_web_page_preview": True})
                    data = response.json()
                    if not response.is_success or not data.get("ok"):
                        raise RuntimeError(str(data.get("description") or response.status_code))
                    sent += 1
                    log_broadcast_target(broadcast_id=broadcast_id, telegram_id=user_id, language_code=str(user.get("preferred_language") or "vi"), status="sent")
                except Exception as exc:
                    failed += 1
                    log_broadcast_target(broadcast_id=broadcast_id, telegram_id=user_id, language_code=str(user.get("preferred_language") or "vi"), status="failed", error_text=str(exc)[:500])
                await asyncio.sleep(0.04)
        with connection() as conn:
            conn.execute("UPDATE bot_broadcast_logs SET sent_total=? WHERE id=?", (sent, broadcast_id))
        admin_repo.audit("manager_bot.broadcast", f"Broadcast từ Telegram: {sent} thành công, {failed} lỗi", entity_type="broadcast", entity_id=str(broadcast_id), metadata={"sent": sent, "failed": failed, "source": "manager_bot"})
        await self._send(client, manager_token, admin_id, f"📣 Broadcast hoàn tất\n\n✅ Thành công: {sent}\n❌ Lỗi: {failed}\nTổng: {len(users)}")

    async def _maybe_send_alerts(self, client: httpx.AsyncClient, token: str, admin_id: int, cfg: dict[str, Any]) -> None:
        if not cfg.get("alerts_enabled"):
            self._last_alert_signature = None
            return
        now = time.time()
        if now - self._last_alert_check < 60:
            return
        self._last_alert_check = now
        metrics = admin_repo.dashboard_metrics()
        signature = (
            int(metrics["orders_failed_today"]),
            int(metrics["payment_attention"]),
            int(metrics["loss_products"]),
            int(metrics["orders_pending"]),
        )
        if self._last_alert_signature is None:
            self._last_alert_signature = signature
            return
        previous = self._last_alert_signature
        self._last_alert_signature = signature
        increased = [signature[i] > previous[i] for i in range(4)]
        if not any(increased):
            return
        lines = ["🚨 SmartOps phát hiện thay đổi cần chú ý", ""]
        labels = ["Đơn lỗi hôm nay", "Giao dịch cần xử lý", "Sản phẩm lỗ", "Đơn đang xử lý"]
        for idx, changed in enumerate(increased):
            if changed:
                lines.append(f"• {labels[idx]}: {previous[idx]} → {signature[idx]}")
        await self._send(client, token, admin_id, "\n".join(lines), keyboard=[[{"text": "Xem chi tiết", "callback_data": "mgr:errors"}]])


manager_bot_service = ManagerBotService()
