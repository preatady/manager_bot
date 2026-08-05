from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import settings
from app.database import process_sepay_payment

SEPAY_V2_TRANSACTIONS_URL = "https://userapi.sepay.vn/v2/transactions"


def _topup_pattern() -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(settings.topup_prefix)}[A-Z0-9]+\b", re.IGNORECASE)


def _transaction_content(tx: dict[str, Any]) -> str:
    parts = [
        tx.get("transaction_content"),
        tx.get("code"),
        tx.get("reference_number"),
    ]
    return " ".join(str(x).strip() for x in parts if x is not None and str(x).strip())


def _transaction_id(tx: dict[str, Any]) -> str:
    for key in ("id", "reference_number", "code"):
        value = tx.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _incoming_amount(tx: dict[str, Any]) -> int:
    try:
        return int(tx.get("amount_in") or 0)
    except (TypeError, ValueError):
        return 0


async def notify_topup_success(result: dict[str, Any]) -> None:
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
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{settings.bot_token}/sendMessage",
                json={"chat_id": int(telegram_id), "text": text},
            )
    except Exception:
        # The money is already committed. Telegram notification is best-effort.
        pass


async def reconcile_sepay_transactions(
    *,
    hours: int = 72,
    max_pages: int = 10,
    notify_callback=None,
) -> dict[str, Any]:
    """Pull recent incoming SePay transactions and replay missing topups safely.

    process_sepay_payment() is idempotent by SePay transaction ID and uses an
    IMMEDIATE SQLite transaction, so webhook delivery and reconciliation may run
    concurrently without double-crediting a user.
    """
    token = str(settings.sepay_api_token or "").strip()
    if not token:
        raise RuntimeError("Chưa cấu hình SEPAY_API_TOKEN để đối soát chủ động.")

    hours = max(1, min(int(hours or 72), 24 * 30))
    max_pages = max(1, min(int(max_pages or 10), 50))
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)

    params_base = {
        "transaction_date_from": start.strftime("%Y-%m-%d %H:%M:%S"),
        "transaction_date_to": now.strftime("%Y-%m-%d %H:%M:%S"),
        "transfer_type": "in",
        "transaction_date_sort": "asc",
        "per_page": 100,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }

    stats: dict[str, Any] = {
        "hours": hours,
        "pages": 0,
        "scanned": 0,
        "matched": 0,
        "pending_approval": 0,
        "credited": 0,
        "duplicate": 0,
        "unmatched": 0,
        "amount_mismatch": 0,
        "request_already_paid": 0,
        "request_pending_approval": 0,
        "ignored": 0,
        "credited_items": [],
    }
    pattern = _topup_pattern()

    timeout = httpx.Timeout(15.0, connect=8.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        for page in range(1, max_pages + 1):
            params = {**params_base, "page": page}
            response = await client.get(SEPAY_V2_TRANSACTIONS_URL, params=params, headers=headers)
            if response.status_code == 401:
                raise RuntimeError("SEPAY_API_TOKEN không hợp lệ hoặc đã bị thu hồi.")
            if response.status_code == 429:
                retry_after = float(response.headers.get("retry-after") or response.headers.get("x-sepay-userapi-retry-after") or 1)
                await asyncio.sleep(max(1.0, retry_after))
                response = await client.get(SEPAY_V2_TRANSACTIONS_URL, params=params, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("status") not in {"success", 200, "200", None}:
                raise RuntimeError(f"SePay trả dữ liệu không hợp lệ: {payload.get('status') if isinstance(payload, dict) else 'unknown'}")

            transactions = payload.get("data") or []
            if not isinstance(transactions, list):
                raise RuntimeError("SePay không trả về danh sách giao dịch.")

            stats["pages"] += 1
            stats["scanned"] += len(transactions)

            for tx in transactions:
                if not isinstance(tx, dict):
                    stats["ignored"] += 1
                    continue
                amount = _incoming_amount(tx)
                if amount <= 0:
                    stats["ignored"] += 1
                    continue
                content = _transaction_content(tx)
                match = pattern.search(content.upper())
                if not match:
                    stats["ignored"] += 1
                    continue
                tx_id = _transaction_id(tx)
                if not tx_id:
                    stats["ignored"] += 1
                    continue

                stats["matched"] += 1
                result = process_sepay_payment(
                    sepay_transaction_id=tx_id,
                    request_code=match.group(0).upper(),
                    amount_vnd=amount,
                    transfer_content=content,
                    raw_payload=json.dumps(tx, ensure_ascii=False, sort_keys=True),
                )
                status = str(result.get("result") or "ignored")
                if status in stats:
                    stats[status] += 1
                else:
                    stats["ignored"] += 1
                if status == "credited":
                    stats["credited_items"].append(result)
                    if notify_callback is not None:
                        try:
                            maybe = notify_callback(result)
                            if hasattr(maybe, "__await__"):
                                await maybe
                        except Exception:
                            # Notification failure must never undo a credited balance.
                            pass

            pagination = ((payload.get("meta") or {}).get("pagination") or {}) if isinstance(payload, dict) else {}
            has_more = bool(pagination.get("has_more"))
            if not has_more or not transactions:
                break
            # SePay documents a 3 req/s rate limit; stay comfortably below it.
            await asyncio.sleep(0.38)

    return stats
