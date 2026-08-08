from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database import connection
from app.utils import utc_now_iso

COMPLETED_STATUSES = ("completed", "success", "delivered", "done")
PENDING_STATUSES = ("pending", "purchasing", "processing")
FAILED_STATUSES = ("failed", "refunded", "cancelled", "canceled", "rejected", "expired")


def initialize_admin_database() -> None:
    with connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admin_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_customer_meta (
                telegram_id INTEGER PRIMARY KEY,
                note TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '',
                is_blocked INTEGER NOT NULL DEFAULT 0,
                risk_level TEXT NOT NULL DEFAULT 'normal',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_order_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_admin_order_notes_order
                ON admin_order_notes(order_id, id DESC);

            CREATE TABLE IF NOT EXISTS admin_product_ops (
                product_id TEXT PRIMARY KEY,
                is_paused INTEGER NOT NULL DEFAULT 0,
                min_profit_vnd INTEGER,
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_balance_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                amount_vnd INTEGER NOT NULL,
                balance_before INTEGER NOT NULL,
                balance_after INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_admin_balance_user
                ON admin_balance_adjustments(telegram_id, id DESC);

            CREATE TABLE IF NOT EXISTS admin_chat_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                direction TEXT NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'text',
                content TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'bot',
                metadata_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_admin_chat_user
                ON admin_chat_logs(telegram_id, id DESC);

            CREATE INDEX IF NOT EXISTS idx_admin_chat_created
                ON admin_chat_logs(id DESC);

            CREATE TABLE IF NOT EXISTS admin_catalog_display_settings (
                category TEXT PRIMARY KEY,
                display_mode TEXT NOT NULL DEFAULT 'hybrid',
                page_size INTEGER NOT NULL DEFAULT 4,
                max_visible INTEGER NOT NULL DEFAULT 0,
                soldout_behavior TEXT NOT NULL DEFAULT 'push_bottom',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_product_display_rules (
                product_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                is_visible INTEGER NOT NULL DEFAULT 1,
                base_position INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_product_display_category_position
                ON admin_product_display_rules(category, base_position, product_id);
            """
        )


        # v19: Smart Priority catalog display. These migrations are local to
        # Catalog Display and preserve all existing rules/data.
        catalog_setting_columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(admin_catalog_display_settings)").fetchall()
        }
        if "sort_strategy" not in catalog_setting_columns:
            conn.execute(
                "ALTER TABLE admin_catalog_display_settings "
                "ADD COLUMN sort_strategy TEXT NOT NULL DEFAULT 'balanced'"
            )

        catalog_rule_columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(admin_product_display_rules)").fetchall()
        }
        if "is_pinned" not in catalog_rule_columns:
            conn.execute(
                "ALTER TABLE admin_product_display_rules "
                "ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0"
            )


        # v13.1: idempotency key for manual balance credits. This prevents
        # a slow/double submit from crediting the same user twice.
        balance_columns = {
            str(row["name"]) for row in conn.execute("PRAGMA table_info(admin_balance_adjustments)").fetchall()
        }
        if "request_id" not in balance_columns:
            conn.execute("ALTER TABLE admin_balance_adjustments ADD COLUMN request_id TEXT")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_admin_balance_request
            ON admin_balance_adjustments(request_id)
            WHERE request_id IS NOT NULL AND request_id <> ''
            """
        )

        defaults = {
            "profit_guard_mode": "warn",
            "profit_guard_min_vnd": "5000",
            "vip_threshold_vnd": "1000000",
            # 200 sự kiện ≈ khoảng 100 lượt hỏi/đáp. Đủ để CSKH tra cứu gần đây
            # nhưng vẫn giữ database nhỏ. Có thể đổi trong Hệ thống > Lưu lịch sử chat.
            "chat_log_limit_per_user": "200",
            # OFF mặc định để giữ quy trình duyệt nạp thủ công an toàn.
            # Khi bật, chỉ giao dịch SePay MỚI khớp đúng mã + số tiền mới
            # được cộng tự động; hàng chờ cũ vẫn cần admin duyệt.
            "sepay_auto_approve": "0",
            # Dedicated Telegram manager bot. Token is kept server-side only; UI only shows a mask.
            "manager_bot_token": "",
            "manager_bot_admin_id": "0",
            "manager_bot_enabled": "0",
            "manager_bot_alerts": "1",
            # Membership gate cho /start. Mặc định OFF để không ảnh hưởng bot đang chạy.
            "membership_gate_enabled": "0",
            "membership_gate_chat_ref": "",
            "membership_gate_chat_id": "",
            "membership_gate_join_url": "",
            "membership_gate_label": "",
        }
        for key, value in defaults.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO admin_settings(setting_key, setting_value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, value, utc_now_iso()),
            )


def get_setting(key: str, default: str = "") -> str:
    with connection() as conn:
        row = conn.execute(
            "SELECT setting_value FROM admin_settings WHERE setting_key = ?", (key,)
        ).fetchone()
    return str(row["setting_value"]) if row else default


def set_setting(key: str, value: str) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_settings(setting_key, setting_value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = excluded.updated_at
            """,
            (str(key), str(value), utc_now_iso()),
        )


def sepay_auto_approve_enabled() -> bool:
    """Trạng thái auto duyệt nạp, lưu bền trong admin_settings."""
    return get_setting("sepay_auto_approve", "0").strip().lower() in {
        "1", "true", "yes", "on", "enabled", "enable"
    }


def set_sepay_auto_approve(enabled: bool) -> None:
    set_setting("sepay_auto_approve", "1" if enabled else "0")




def manager_bot_config(*, include_token: bool = False) -> dict[str, Any]:
    token = get_setting("manager_bot_token", "").strip()
    try:
        admin_id = int(get_setting("manager_bot_admin_id", "0") or 0)
    except (TypeError, ValueError):
        admin_id = 0
    enabled = get_setting("manager_bot_enabled", "0").strip().lower() in {"1","true","yes","on","enabled"}
    alerts_enabled = get_setting("manager_bot_alerts", "1").strip().lower() in {"1","true","yes","on","enabled"}
    masked = ""
    if token:
        left, sep, right = token.partition(":")
        if sep:
            masked = f"{left[:4]}••••:{'•' * max(4, min(10, len(right)-4))}{right[-4:]}"
        else:
            masked = "••••••" + token[-4:]
    result = {
        "admin_id": admin_id,
        "enabled": enabled,
        "alerts_enabled": alerts_enabled,
        "configured": bool(token and admin_id > 0),
        "token_masked": masked,
    }
    if include_token:
        result["token"] = token
    return result


def save_manager_bot_config(*, token: str | None, admin_id: int, enabled: bool, alerts_enabled: bool) -> None:
    current = manager_bot_config(include_token=True)
    clean_token = str(token or "").strip()
    if clean_token:
        set_setting("manager_bot_token", clean_token)
    elif not current.get("token"):
        set_setting("manager_bot_token", "")
    set_setting("manager_bot_admin_id", str(int(admin_id)))
    set_setting("manager_bot_enabled", "1" if enabled else "0")
    set_setting("manager_bot_alerts", "1" if alerts_enabled else "0")


def set_manager_bot_enabled(enabled: bool) -> None:
    set_setting("manager_bot_enabled", "1" if enabled else "0")


def set_manager_bot_alerts(enabled: bool) -> None:
    set_setting("manager_bot_alerts", "1" if enabled else "0")

def audit(
    action: str,
    summary: str,
    *,
    entity_type: str = "",
    entity_id: str = "",
    metadata: dict[str, Any] | None = None,
    ip_address: str = "",
) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_audit_logs(
                actor, action, entity_type, entity_id, summary,
                metadata_json, ip_address, created_at
            ) VALUES ('admin', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(action), str(entity_type), str(entity_id), str(summary),
                json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
                str(ip_address), utc_now_iso(),
            ),
        )


def list_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM admin_audit_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
    return [dict(row) for row in rows]


CHAT_LOG_LIMIT_DEFAULT = 200
CHAT_LOG_LIMIT_MIN = 20
CHAT_LOG_LIMIT_MAX = 1000


def _clamp_chat_log_limit(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = CHAT_LOG_LIMIT_DEFAULT
    return max(CHAT_LOG_LIMIT_MIN, min(CHAT_LOG_LIMIT_MAX, number))


def chat_retention_settings() -> dict[str, int]:
    """Cấu hình giữ lịch sử chat theo từng khách hàng."""
    limit = _clamp_chat_log_limit(
        get_setting("chat_log_limit_per_user", str(CHAT_LOG_LIMIT_DEFAULT))
    )
    return {
        "limit_per_user": limit,
        "min": CHAT_LOG_LIMIT_MIN,
        "max": CHAT_LOG_LIMIT_MAX,
    }


def _prune_chat_logs_for_user(conn: sqlite3.Connection, telegram_id: int, limit: int) -> int:
    """Chỉ giữ N bản ghi mới nhất của một khách hàng."""
    cursor = conn.execute(
        """
        DELETE FROM admin_chat_logs
        WHERE telegram_id = ?
          AND id IN (
              SELECT id
              FROM admin_chat_logs
              WHERE telegram_id = ?
              ORDER BY id DESC
              LIMIT -1 OFFSET ?
          )
        """,
        (int(telegram_id), int(telegram_id), int(limit)),
    )
    return max(0, int(cursor.rowcount or 0))


def prune_all_chat_logs(limit: int | None = None) -> int:
    """Dọn lịch sử cũ của toàn bộ khách. Dùng khi admin đổi giới hạn."""
    safe_limit = _clamp_chat_log_limit(
        limit if limit is not None else get_setting(
            "chat_log_limit_per_user", str(CHAT_LOG_LIMIT_DEFAULT)
        )
    )
    deleted = 0
    try:
        with connection() as conn:
            user_rows = conn.execute(
                "SELECT DISTINCT telegram_id FROM admin_chat_logs"
            ).fetchall()
            for row in user_rows:
                deleted += _prune_chat_logs_for_user(
                    conn, int(row["telegram_id"]), safe_limit
                )
    except (TypeError, ValueError, sqlite3.Error):
        return deleted
    return deleted


def set_chat_retention_limit(limit: int) -> tuple[int, int]:
    """Lưu giới hạn và dọn ngay dữ liệu cũ. Trả về (limit, số dòng đã xóa)."""
    safe_limit = _clamp_chat_log_limit(limit)
    set_setting("chat_log_limit_per_user", str(safe_limit))
    deleted = prune_all_chat_logs(safe_limit)
    return safe_limit, deleted


def log_chat_message(
    telegram_id: int,
    *,
    direction: str,
    event_type: str = "text",
    content: str = "",
    source: str = "bot",
    metadata: dict[str, Any] | None = None,
) -> None:
    """Ghi lịch sử tương tác rồi tự xóa bản ghi cũ vượt giới hạn mỗi khách."""
    try:
        clean_direction = "inbound" if str(direction).lower() == "inbound" else "outbound"
        clean_type = str(event_type or "text").strip().lower()[:40] or "text"
        clean_source = str(source or "bot").strip().lower()[:40] or "bot"
        # Tin nhắn Telegram bình thường ngắn; chặn payload quá lớn để DB không phình.
        clean_content = str(content or "").replace("\x00", "").strip()[:4000]
        clean_metadata = json.dumps(
            metadata or {}, ensure_ascii=False, sort_keys=True
        )[:6000]
        with connection() as conn:
            row = conn.execute(
                "SELECT setting_value FROM admin_settings WHERE setting_key = ?",
                ("chat_log_limit_per_user",),
            ).fetchone()
            limit = _clamp_chat_log_limit(
                row["setting_value"] if row else CHAT_LOG_LIMIT_DEFAULT
            )
            conn.execute(
                """
                INSERT INTO admin_chat_logs(
                    telegram_id, direction, event_type, content,
                    source, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(telegram_id),
                    clean_direction,
                    clean_type,
                    clean_content,
                    clean_source,
                    clean_metadata,
                    utc_now_iso(),
                ),
            )
            # Mỗi khách chỉ giữ N event gần nhất (cả khách + bot) để lịch sử vẫn liền mạch.
            _prune_chat_logs_for_user(conn, int(telegram_id), limit)
    except (TypeError, ValueError, sqlite3.Error):
        # Chat log là dữ liệu quan sát; lỗi ghi log không được làm bot ngừng trả lời.
        return


def list_chat_logs(telegram_id: int, limit: int = 200) -> list[dict[str, Any]]:
    safe_limit = max(1, min(500, int(limit)))
    try:
        with connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM admin_chat_logs
                WHERE telegram_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(telegram_id), safe_limit),
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    # Giao diện chat cần thứ tự cũ -> mới.
    return [dict(row) for row in reversed(rows)]


def _scalar(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> int:
    row = conn.execute(sql, params).fetchone()
    return int((row[0] if row else 0) or 0)


def dashboard_metrics() -> dict[str, Any]:
    today = datetime.now(timezone.utc).date().isoformat()
    seven_days = (datetime.now(timezone.utc).date() - timedelta(days=6)).isoformat()
    completed_placeholders = ",".join("?" for _ in COMPLETED_STATUSES)
    pending_placeholders = ",".join("?" for _ in PENDING_STATUSES)
    failed_placeholders = ",".join("?" for _ in FAILED_STATUSES)

    with connection() as conn:
        users_total = _scalar(conn, "SELECT COUNT(*) FROM bot_users")
        users_new_today = _scalar(
            conn, "SELECT COUNT(*) FROM bot_users WHERE substr(created_at,1,10) = ?", (today,)
        )
        total_balance = _scalar(conn, "SELECT COALESCE(SUM(balance_vnd),0) FROM bot_users")
        orders_today = _scalar(
            conn, "SELECT COUNT(*) FROM bot_orders WHERE substr(created_at,1,10) = ?", (today,)
        )
        orders_pending = _scalar(
            conn,
            f"SELECT COUNT(*) FROM bot_orders WHERE lower(status) IN ({pending_placeholders})",
            PENDING_STATUSES,
        )
        orders_failed_today = _scalar(
            conn,
            f"SELECT COUNT(*) FROM bot_orders WHERE lower(status) IN ({failed_placeholders}) AND substr(created_at,1,10)=?",
            (*FAILED_STATUSES, today),
        )
        revenue_today = _scalar(
            conn,
            f"SELECT COALESCE(SUM(total_vnd),0) FROM bot_orders WHERE lower(status) IN ({completed_placeholders}) AND substr(created_at,1,10)=?",
            (*COMPLETED_STATUSES, today),
        )
        revenue_7d = _scalar(
            conn,
            f"SELECT COALESCE(SUM(total_vnd),0) FROM bot_orders WHERE lower(status) IN ({completed_placeholders}) AND substr(created_at,1,10)>=?",
            (*COMPLETED_STATUSES, seven_days),
        )
        topup_today = _scalar(
            conn,
            "SELECT COALESCE(SUM(amount_vnd),0) FROM bot_topup_requests WHERE status='paid' AND substr(updated_at,1,10)=?",
            (today,),
        ) + _scalar(
            conn,
            "SELECT COALESCE(SUM(amount_vnd),0) FROM admin_balance_adjustments WHERE amount_vnd>0 AND substr(created_at,1,10)=?",
            (today,),
        )
        payment_pending_approval = _scalar(
            conn,
            "SELECT COUNT(*) FROM sepay_transactions WHERE status='pending_approval'",
        )
        payment_review_issues = _scalar(
            conn,
            "SELECT COUNT(*) FROM sepay_transactions WHERE status IN ('unmatched','amount_mismatch','request_already_paid','request_pending_approval')",
        )
        payment_attention = payment_pending_approval + payment_review_issues
        completed_today = _scalar(
            conn,
            f"SELECT COUNT(*) FROM bot_orders WHERE lower(status) IN ({completed_placeholders}) AND substr(created_at,1,10)=?",
            (*COMPLETED_STATUSES, today),
        )
        products_total = _scalar(conn, "SELECT COUNT(*) FROM product_prices")
        loss_products = _scalar(
            conn,
            "SELECT COUNT(*) FROM product_prices WHERE effective_price_vnd < source_price_vnd",
        )
        low_margin_products = _scalar(
            conn,
            "SELECT COUNT(*) FROM product_prices WHERE effective_price_vnd >= source_price_vnd AND effective_price_vnd - source_price_vnd < ?",
            (int(get_setting("profit_guard_min_vnd", "5000") or 5000),),
        )

        profit_today = _scalar(
            conn,
            f"""
            SELECT COALESCE(SUM(
                o.total_vnd - COALESCE(p.source_price_vnd,0) * CASE WHEN o.quantity > 0 THEN o.quantity ELSE 1 END
            ),0)
            FROM bot_orders o
            LEFT JOIN product_prices p ON p.product_id = o.product_id
            WHERE lower(o.status) IN ({completed_placeholders})
              AND substr(o.created_at,1,10)=?
            """,
            (*COMPLETED_STATUSES, today),
        )

        daily_rows = conn.execute(
            f"""
            SELECT substr(created_at,1,10) AS day,
                   COUNT(*) AS orders,
                   COALESCE(SUM(CASE WHEN lower(status) IN ({completed_placeholders}) THEN total_vnd ELSE 0 END),0) AS revenue
            FROM bot_orders
            WHERE substr(created_at,1,10) >= ?
            GROUP BY substr(created_at,1,10)
            ORDER BY day ASC
            """,
            (*COMPLETED_STATUSES, seven_days),
        ).fetchall()

        recent_orders = conn.execute(
            """
            SELECT o.*, u.full_name, u.username
            FROM bot_orders o
            LEFT JOIN bot_users u ON u.telegram_id = o.telegram_id
            ORDER BY o.id DESC LIMIT 8
            """
        ).fetchall()

    by_day = {str(row["day"]): dict(row) for row in daily_rows}
    chart = []
    for offset in range(7):
        day = (datetime.now(timezone.utc).date() - timedelta(days=6-offset)).isoformat()
        row = by_day.get(day, {})
        chart.append({"day": day, "orders": int(row.get("orders") or 0), "revenue": int(row.get("revenue") or 0)})

    success_rate = round((completed_today / orders_today * 100), 1) if orders_today else 0.0
    return {
        "users_total": users_total,
        "users_new_today": users_new_today,
        "total_balance": total_balance,
        "orders_today": orders_today,
        "orders_pending": orders_pending,
        "orders_failed_today": orders_failed_today,
        "revenue_today": revenue_today,
        "revenue_7d": revenue_7d,
        "profit_today": profit_today,
        "topup_today": topup_today,
        "payment_attention": payment_attention,
        "payment_pending_approval": payment_pending_approval,
        "payment_review_issues": payment_review_issues,
        "completed_today": completed_today,
        "success_rate": success_rate,
        "products_total": products_total,
        "loss_products": loss_products,
        "low_margin_products": low_margin_products,
        "chart": chart,
        "recent_orders": [dict(row) for row in recent_orders],
    }


def list_orders(
    *, search: str = "", status: str = "", provider: str = "", page: int = 1, per_page: int = 30
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(o.order_code LIKE ? OR o.product_name LIKE ? OR u.full_name LIKE ? OR u.username LIKE ? OR CAST(o.telegram_id AS TEXT) LIKE ?)")
        params.extend([like, like, like, like, like])
    if status:
        clauses.append("lower(o.status) = ?")
        params.append(status.lower())
    if provider:
        clauses.append("lower(o.provider) = ?")
        params.append(provider.lower())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    page = max(1, int(page)); per_page = max(10, min(100, int(per_page)))
    with connection() as conn:
        total = _scalar(conn, f"SELECT COUNT(*) FROM bot_orders o LEFT JOIN bot_users u ON u.telegram_id=o.telegram_id{where}", tuple(params))
        rows = conn.execute(
            f"""
            SELECT o.*, u.full_name, u.username, u.balance_vnd
            FROM bot_orders o LEFT JOIN bot_users u ON u.telegram_id=o.telegram_id
            {where}
            ORDER BY o.id DESC LIMIT ? OFFSET ?
            """,
            (*params, per_page, (page-1)*per_page),
        ).fetchall()
    return {"items": [dict(r) for r in rows], "total": total, "page": page, "pages": max(1, (total+per_page-1)//per_page)}


def order_detail(order_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT o.*, u.full_name, u.username, u.balance_vnd, u.preferred_language
            FROM bot_orders o LEFT JOIN bot_users u ON u.telegram_id=o.telegram_id
            WHERE o.id=?
            """, (int(order_id),)
        ).fetchone()
        notes = conn.execute(
            "SELECT * FROM admin_order_notes WHERE order_id=? ORDER BY id DESC", (int(order_id),)
        ).fetchall()
    if not row:
        return None
    result = dict(row); result["notes"] = [dict(n) for n in notes]
    return result


def add_order_note(order_id: int, note: str) -> None:
    note = str(note or "").strip()
    if not note:
        raise ValueError("Ghi chú không được để trống.")
    with connection() as conn:
        conn.execute(
            "INSERT INTO admin_order_notes(order_id,note,created_at) VALUES (?,?,?)",
            (int(order_id), note[:2000], utc_now_iso()),
        )


def admin_refund_order(order_id: int, reason: str) -> dict[str, Any]:
    reason = str(reason or "").strip()
    if len(reason) < 3:
        raise ValueError("Hãy nhập lý do hoàn tiền rõ ràng.")
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute("SELECT * FROM bot_orders WHERE id=?", (int(order_id),)).fetchone()
        if not order:
            raise ValueError("Không tìm thấy đơn hàng.")
        status = str(order["status"] or "").lower()
        if status in {"refunded", "failed"}:
            raise ValueError("Đơn này đã được hoàn tiền trước đó.")
        if status in COMPLETED_STATUSES:
            raise ValueError("Đơn đã giao thành công. Không tự động hoàn để tránh thất thoát; hãy kiểm tra thủ công.")
        user = conn.execute("SELECT balance_vnd FROM bot_users WHERE telegram_id=?", (int(order["telegram_id"]),)).fetchone()
        if not user:
            raise ValueError("Không tìm thấy khách hàng của đơn.")
        new_balance = int(user["balance_vnd"] or 0) + int(order["total_vnd"] or 0)
        now = utc_now_iso()
        conn.execute("UPDATE bot_users SET balance_vnd=?, updated_at=? WHERE telegram_id=?", (new_balance, now, int(order["telegram_id"])))
        conn.execute("UPDATE bot_orders SET status='refunded', error_text=?, updated_at=? WHERE id=?", (reason[:1500], now, int(order_id)))
    return {"order_id": int(order_id), "telegram_id": int(order["telegram_id"]), "amount_vnd": int(order["total_vnd"]), "new_balance": new_balance}


def list_customers(*, search: str = "", segment: str = "", page: int = 1, per_page: int = 30) -> dict[str, Any]:
    vip = int(get_setting("vip_threshold_vnd", "1000000") or 1_000_000)
    clauses: list[str] = []
    params: list[Any] = []
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(u.full_name LIKE ? OR u.username LIKE ? OR CAST(u.telegram_id AS TEXT) LIKE ?)")
        params.extend([like, like, like])
    segment_clause = {
        "vip": "COALESCE(s.total_spent,0) >= ?",
        "new": "julianday(u.created_at) >= julianday('now','-7 day')",
        "balance": "u.balance_vnd > 0",
        "inactive": "julianday(u.updated_at) < julianday('now','-30 day')",
        "blocked": "COALESCE(m.is_blocked,0)=1",
        "error": "COALESCE(s.failed_orders,0)>0",
    }.get(segment)
    if segment_clause:
        clauses.append(segment_clause)
        if segment == "vip": params.append(vip)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    page=max(1,int(page)); per_page=max(10,min(100,int(per_page)))
    base = """
        FROM bot_users u
        LEFT JOIN (
            SELECT telegram_id, COUNT(*) order_count,
                   SUM(CASE WHEN lower(status) IN ('completed','success','delivered','done') THEN total_vnd ELSE 0 END) total_spent,
                   SUM(CASE WHEN lower(status) IN ('failed','refunded') THEN 1 ELSE 0 END) failed_orders,
                   MAX(created_at) last_order_at
            FROM bot_orders GROUP BY telegram_id
        ) s ON s.telegram_id=u.telegram_id
        LEFT JOIN (
            SELECT telegram_id, SUM(amount_vnd) total_topup
            FROM (
                SELECT telegram_id, amount_vnd
                FROM bot_topup_requests
                WHERE status='paid'
                UNION ALL
                SELECT telegram_id, amount_vnd
                FROM admin_balance_adjustments
                WHERE amount_vnd>0
            ) all_topups
            GROUP BY telegram_id
        ) p ON p.telegram_id=u.telegram_id
        LEFT JOIN admin_customer_meta m ON m.telegram_id=u.telegram_id
    """
    with connection() as conn:
        total = _scalar(conn, "SELECT COUNT(*) "+base+where, tuple(params))
        query = """SELECT u.*, COALESCE(s.order_count,0) order_count, COALESCE(s.total_spent,0) total_spent,
                      COALESCE(s.failed_orders,0) failed_orders, s.last_order_at,
                      COALESCE(p.total_topup,0) total_topup, COALESCE(m.tags,'') tags,
                      COALESCE(m.is_blocked,0) is_blocked, COALESCE(m.risk_level,'normal') risk_level
            """ + base + where + " ORDER BY u.created_at DESC LIMIT ? OFFSET ?"
        rows = conn.execute(query, (*params, per_page, (page-1)*per_page)).fetchall()
    return {"items":[dict(r) for r in rows], "total":total, "page":page, "pages":max(1,(total+per_page-1)//per_page), "vip_threshold":vip}


def customer_detail(telegram_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        user=conn.execute("SELECT * FROM bot_users WHERE telegram_id=?", (int(telegram_id),)).fetchone()
        if not user: return None
        meta=conn.execute("SELECT * FROM admin_customer_meta WHERE telegram_id=?", (int(telegram_id),)).fetchone()
        orders=conn.execute("SELECT * FROM bot_orders WHERE telegram_id=? ORDER BY id DESC LIMIT 50", (int(telegram_id),)).fetchall()
        topups=conn.execute("SELECT * FROM bot_topup_requests WHERE telegram_id=? ORDER BY id DESC LIMIT 30", (int(telegram_id),)).fetchall()
        transactions=conn.execute("SELECT * FROM sepay_transactions WHERE telegram_id=? ORDER BY created_at DESC LIMIT 30", (int(telegram_id),)).fetchall()
        adjustments=conn.execute("SELECT * FROM admin_balance_adjustments WHERE telegram_id=? ORDER BY id DESC LIMIT 30", (int(telegram_id),)).fetchall()
        chat_rows=conn.execute(
            "SELECT * FROM admin_chat_logs WHERE telegram_id=? ORDER BY id DESC LIMIT 200",
            (int(telegram_id),),
        ).fetchall()
        summary=conn.execute("""
            SELECT COUNT(*) order_count,
            COALESCE(SUM(CASE WHEN lower(status) IN ('completed','success','delivered','done') THEN total_vnd ELSE 0 END),0) total_spent,
            COALESCE(SUM(CASE WHEN lower(status) IN ('failed','refunded') THEN 1 ELSE 0 END),0) failed_orders
            FROM bot_orders WHERE telegram_id=?
        """, (int(telegram_id),)).fetchone()
        chat_count=_scalar(conn, "SELECT COUNT(*) FROM admin_chat_logs WHERE telegram_id=?", (int(telegram_id),))
        paid_topup=_scalar(conn, "SELECT COALESCE(SUM(amount_vnd),0) FROM bot_topup_requests WHERE telegram_id=? AND status='paid'", (int(telegram_id),))
        manual_topup=_scalar(conn, "SELECT COALESCE(SUM(amount_vnd),0) FROM admin_balance_adjustments WHERE telegram_id=? AND amount_vnd>0", (int(telegram_id),))
    summary_data=dict(summary)
    summary_data["chat_count"]=chat_count
    summary_data["total_topup"]=paid_topup+manual_topup
    return {
        "user":dict(user),
        "meta":dict(meta) if meta else {"note":"","tags":"","is_blocked":0,"risk_level":"normal"},
        "orders":[dict(x) for x in orders],
        "topups":[dict(x) for x in topups],
        "transactions":[dict(x) for x in transactions],
        "adjustments":[dict(x) for x in adjustments],
        "chat_logs":[dict(x) for x in reversed(chat_rows)],
        "summary":summary_data,
    }


def adjust_customer_balance(
    telegram_id: int,
    amount_vnd: int,
    reason: str,
    *,
    request_id: str = "",
) -> dict[str, Any]:
    amount_vnd = int(amount_vnd)
    reason = str(reason or "").strip()
    request_id = str(request_id or "").strip()[:120]
    if amount_vnd == 0:
        raise ValueError("Số tiền điều chỉnh phải khác 0.")
    now = utc_now_iso()
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")

        # An idempotency key is only used by operations that explicitly pass it.
        # If the same form is submitted again because the browser/server was slow,
        # return the original result instead of applying the money twice.
        if request_id:
            previous = conn.execute(
                """
                SELECT telegram_id, amount_vnd, balance_before, balance_after
                FROM admin_balance_adjustments
                WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if previous:
                return {
                    "before": int(previous["balance_before"]),
                    "after": int(previous["balance_after"]),
                    "amount_vnd": int(previous["amount_vnd"]),
                    "duplicate": True,
                }

        row = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id=?", (int(telegram_id),)
        ).fetchone()
        if not row:
            raise ValueError("Không tìm thấy khách hàng.")
        before = int(row["balance_vnd"] or 0)
        after = before + amount_vnd
        conn.execute(
            "UPDATE bot_users SET balance_vnd=?, updated_at=? WHERE telegram_id=?",
            (after, now, int(telegram_id)),
        )
        conn.execute(
            """
            INSERT INTO admin_balance_adjustments(
                telegram_id, amount_vnd, balance_before, balance_after, reason, created_at, request_id
            ) VALUES (?,?,?,?,?,?,?)
            """,
            (int(telegram_id), amount_vnd, before, after, reason[:500], now, request_id or None),
        )
    return {"before": before, "after": after, "amount_vnd": amount_vnd, "duplicate": False}


def save_customer_meta(telegram_id: int, *, note: str, tags: str, is_blocked: bool, risk_level: str) -> None:
    risk_level = risk_level if risk_level in {"normal","watch","high"} else "normal"
    clean_tags = ", ".join(dict.fromkeys(x.strip() for x in str(tags or "").split(",") if x.strip()))[:500]
    with connection() as conn:
        conn.execute("""
            INSERT INTO admin_customer_meta(telegram_id,note,tags,is_blocked,risk_level,updated_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(telegram_id) DO UPDATE SET note=excluded.note,tags=excluded.tags,
                is_blocked=excluded.is_blocked,risk_level=excluded.risk_level,updated_at=excluded.updated_at
        """, (int(telegram_id),str(note or "")[:3000],clean_tags,1 if is_blocked else 0,risk_level,utc_now_iso()))


def is_customer_blocked(telegram_id: int) -> bool:
    try:
        with connection() as conn:
            row=conn.execute("SELECT is_blocked FROM admin_customer_meta WHERE telegram_id=?", (int(telegram_id),)).fetchone()
        return bool(row and row["is_blocked"])
    except sqlite3.OperationalError:
        # Bot van mua duoc neu admin migration chua kip chay. Web server se
        # tu tao bang khi khoi dong; day la fallback an toan cho bot process.
        return False


def list_topup_approval_queue(*, search: str = "", page: int = 1, per_page: int = 30) -> dict[str, Any]:
    """Hàng chờ admin: gồm cả SePay đã xác nhận và request chưa nhận webhook.

    verified: có sepay_transactions.status=pending_approval -> duyệt chuẩn.
    awaiting_sepay: request còn pending nhưng chưa có giao dịch SePay -> không tự coi là đã trả tiền;
                    admin có thể đối soát hoặc duyệt thủ công sau khi tự kiểm tra ngân hàng.
    orphaned: request mang pending_approval nhưng record SePay không còn ở trạng thái pending.
    """
    search = str(search or "").strip()
    page = max(1, int(page)); per_page = max(10, min(100, int(per_page)))
    params: list[Any] = []
    search_sql = ""
    if search:
        like = f"%{search}%"
        search_sql = " AND (t.request_code LIKE ? OR u.full_name LIKE ? OR u.username LIKE ? OR CAST(t.telegram_id AS TEXT) LIKE ?)"
        params.extend([like, like, like, like])
    base = """
        FROM bot_topup_requests t
        LEFT JOIN bot_users u ON u.telegram_id=t.telegram_id
        LEFT JOIN sepay_transactions s ON s.sepay_transaction_id=(
            SELECT sx.sepay_transaction_id
            FROM sepay_transactions sx
            WHERE sx.request_code=t.request_code AND sx.status='pending_approval'
            ORDER BY sx.created_at ASC LIMIT 1
        )
        WHERE t.status IN ('pending','pending_approval')
    """ + search_sql
    with connection() as conn:
        total = _scalar(conn, "SELECT COUNT(*) " + base, tuple(params))
        rows = conn.execute("""
            SELECT t.request_code, t.telegram_id, t.amount_vnd expected_amount,
                   t.status topup_status, t.created_at request_created_at, t.updated_at,
                   u.full_name, u.username, COALESCE(u.balance_vnd,0) current_balance,
                   s.sepay_transaction_id, s.amount_vnd received_amount,
                   s.transfer_content, s.created_at sepay_created_at,
                   CASE
                     WHEN s.sepay_transaction_id IS NOT NULL THEN 'verified'
                     WHEN t.status='pending_approval' THEN 'orphaned'
                     ELSE 'awaiting_sepay'
                   END queue_state
        """ + base + " ORDER BY CASE WHEN s.sepay_transaction_id IS NOT NULL THEN 0 ELSE 1 END, t.created_at ASC LIMIT ? OFFSET ?",
            (*params, per_page, (page-1)*per_page)).fetchall()
        verified_count = _scalar(conn, "SELECT COUNT(*) FROM sepay_transactions WHERE status='pending_approval'")
        verified_amount = _scalar(conn, "SELECT COALESCE(SUM(amount_vnd),0) FROM sepay_transactions WHERE status='pending_approval'")
        waiting_count = _scalar(conn, "SELECT COUNT(*) FROM bot_topup_requests WHERE status='pending'")
        recent = conn.execute("""
            SELECT l.*, u.full_name, u.username
            FROM topup_approval_logs l
            LEFT JOIN bot_users u ON u.telegram_id=l.telegram_id
            ORDER BY l.id DESC LIMIT 20
        """).fetchall()
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "pages": max(1, (total + per_page - 1)//per_page),
        "verified_count": verified_count,
        "verified_amount": verified_amount,
        "waiting_count": waiting_count,
        "recent_approvals": [dict(r) for r in recent],
    }


def list_pending_topup_approvals(*, search: str = "", page: int = 1, per_page: int = 30) -> dict[str, Any]:
    clauses = ["s.status='pending_approval'"]
    params: list[Any] = []
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(s.request_code LIKE ? OR s.transfer_content LIKE ? OR u.full_name LIKE ? OR u.username LIKE ? OR CAST(s.telegram_id AS TEXT) LIKE ?)")
        params.extend([like, like, like, like, like])
    where = " WHERE " + " AND ".join(clauses)
    page=max(1,int(page)); per_page=max(10,min(100,int(per_page)))
    with connection() as conn:
        total=_scalar(conn,"SELECT COUNT(*) FROM sepay_transactions s LEFT JOIN bot_users u ON u.telegram_id=s.telegram_id"+where,tuple(params))
        amount=_scalar(conn,"SELECT COALESCE(SUM(s.amount_vnd),0) FROM sepay_transactions s LEFT JOIN bot_users u ON u.telegram_id=s.telegram_id"+where,tuple(params))
        rows=conn.execute("""
            SELECT s.*, u.full_name, u.username, u.balance_vnd current_balance,
                   t.amount_vnd expected_amount, t.status topup_status
            FROM sepay_transactions s
            LEFT JOIN bot_users u ON u.telegram_id=s.telegram_id
            LEFT JOIN bot_topup_requests t ON t.request_code=s.request_code
        """+where+" ORDER BY s.created_at ASC LIMIT ? OFFSET ?",(*params,per_page,(page-1)*per_page)).fetchall()
    return {"items":[dict(r) for r in rows],"total":total,"amount":amount,"page":page,"pages":max(1,(total+per_page-1)//per_page)}


def list_payments(*, status: str = "", search: str = "", page: int = 1, per_page: int = 40) -> dict[str, Any]:
    clauses=[]; params=[]
    if status: clauses.append("s.status=?"); params.append(status)
    if search:
        like=f"%{search.strip()}%"; clauses.append("(s.request_code LIKE ? OR s.transfer_content LIKE ? OR u.full_name LIKE ? OR CAST(s.telegram_id AS TEXT) LIKE ?)"); params.extend([like,like,like,like])
    where=" WHERE "+" AND ".join(clauses) if clauses else ""
    page=max(1,int(page)); per_page=max(10,min(100,int(per_page)))
    with connection() as conn:
        total=_scalar(conn,"SELECT COUNT(*) FROM sepay_transactions s LEFT JOIN bot_users u ON u.telegram_id=s.telegram_id"+where,tuple(params))
        rows=conn.execute("""
            SELECT s.*, u.full_name, u.username, t.amount_vnd expected_amount, t.status topup_status
            FROM sepay_transactions s
            LEFT JOIN bot_users u ON u.telegram_id=s.telegram_id
            LEFT JOIN bot_topup_requests t ON t.request_code=s.request_code
        """+where+" ORDER BY s.created_at DESC LIMIT ? OFFSET ?",(*params,per_page,(page-1)*per_page)).fetchall()
        stats=conn.execute("SELECT status,COUNT(*) count,COALESCE(SUM(amount_vnd),0) amount FROM sepay_transactions GROUP BY status").fetchall()
    return {"items":[dict(r) for r in rows],"stats":[dict(r) for r in stats],"total":total,"page":page,"pages":max(1,(total+per_page-1)//per_page)}


def marketing_overview() -> dict[str, Any]:
    vip = int(get_setting("vip_threshold_vnd", "1000000") or 1_000_000)
    with connection() as conn:
        logs=conn.execute("""
            SELECT l.*, COALESCE(SUM(CASE WHEN t.status='sent' THEN 1 ELSE 0 END),0) sent_ok,
                   COALESCE(SUM(CASE WHEN t.status<>'sent' THEN 1 ELSE 0 END),0) sent_failed
            FROM bot_broadcast_logs l LEFT JOIN bot_broadcast_targets t ON t.broadcast_id=l.id
            GROUP BY l.id ORDER BY l.id DESC LIMIT 30
        """).fetchall()
        rules=conn.execute("SELECT * FROM bot_auto_broadcast_rules ORDER BY enabled DESC, updated_at DESC").fetchall()
        segments = {
            "new": _scalar(conn, "SELECT COUNT(*) FROM bot_users WHERE julianday(created_at) >= julianday('now','-7 day')"),
            "balance": _scalar(conn, "SELECT COUNT(*) FROM bot_users WHERE balance_vnd > 0"),
            "inactive": _scalar(conn, "SELECT COUNT(*) FROM bot_users WHERE julianday(updated_at) < julianday('now','-30 day')"),
            "blocked": _scalar(conn, "SELECT COUNT(*) FROM admin_customer_meta WHERE is_blocked=1"),
            "error": _scalar(conn, "SELECT COUNT(DISTINCT telegram_id) FROM bot_orders WHERE lower(status) IN ('failed','refunded')"),
            "vip": _scalar(conn, """
                SELECT COUNT(*) FROM (
                    SELECT telegram_id, SUM(total_vnd) total_spent
                    FROM bot_orders
                    WHERE lower(status) IN ('completed','success','delivered','done')
                    GROUP BY telegram_id HAVING total_spent >= ?
                )
            """, (vip,)),
        }
    return {"logs":[dict(r) for r in logs],"rules":[dict(r) for r in rules],"segments":segments}


def product_ops_map() -> dict[str, dict[str, Any]]:
    with connection() as conn:
        rows=conn.execute("SELECT * FROM admin_product_ops").fetchall()
    return {str(r["product_id"]):dict(r) for r in rows}


def paused_product_ids() -> set[str]:
    with connection() as conn:
        rows=conn.execute("SELECT product_id FROM admin_product_ops WHERE is_paused=1").fetchall()
    return {str(r["product_id"]) for r in rows}


def set_product_paused(product_id: str, paused: bool) -> None:
    with connection() as conn:
        conn.execute("""
            INSERT INTO admin_product_ops(product_id,is_paused,updated_at) VALUES (?,?,?)
            ON CONFLICT(product_id) DO UPDATE SET is_paused=excluded.is_paused,updated_at=excluded.updated_at
        """,(str(product_id),1 if paused else 0,utc_now_iso()))


def profit_guard_settings() -> dict[str, Any]:
    return {"mode":get_setting("profit_guard_mode","warn"),"min_profit_vnd":int(get_setting("profit_guard_min_vnd","5000") or 5000)}


def validate_profit_guard(source_vnd: int, sale_vnd: int) -> tuple[bool, str]:
    cfg=profit_guard_settings(); profit=int(sale_vnd)-int(source_vnd)
    if cfg["mode"] == "off": return True, ""
    ok=profit >= int(cfg["min_profit_vnd"])
    return ok, "Giá bán thấp hơn mức lợi nhuận tối thiểu {}đ.".format(f"{cfg['min_profit_vnd']:,}".replace(",",".")) if not ok else ""


# ---------------------------------------------------------------------------
# Telegram catalog display manager
# ---------------------------------------------------------------------------
CATALOG_DISPLAY_DEFAULTS: dict[str, Any] = {
    "display_mode": "smart",
    "sort_strategy": "balanced",
    "page_size": 4,
    "max_visible": 0,
    "soldout_behavior": "push_bottom",
}


def catalog_display_setting(category: str) -> dict[str, Any]:
    category = str(category or "all").strip().lower() or "all"
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM admin_catalog_display_settings WHERE category=?",
            (category,),
        ).fetchone()
    result = {"category": category, **CATALOG_DISPLAY_DEFAULTS}
    if row:
        result.update(dict(row))
    result["page_size"] = max(1, min(12, int(result.get("page_size") or 4)))
    result["max_visible"] = max(0, int(result.get("max_visible") or 0))

    # v18 used hybrid/auto. v19 folds both into Smart Priority so old databases
    # upgrade without requiring the admin to reset every category.
    mode = str(result.get("display_mode") or "smart")
    if mode in {"hybrid", "auto"}:
        mode = "smart"
    if mode not in {"smart", "manual"}:
        mode = "smart"
    result["display_mode"] = mode

    strategy = str(result.get("sort_strategy") or "balanced")
    if strategy not in {"balanced", "best_selling", "stock", "price_low", "price_high", "name"}:
        strategy = "balanced"
    result["sort_strategy"] = strategy

    if result.get("soldout_behavior") not in {"push_bottom", "hide", "keep"}:
        result["soldout_behavior"] = "push_bottom"
    return result


def catalog_display_rule_map(category: str | None = None) -> dict[str, dict[str, Any]]:
    with connection() as conn:
        if category:
            rows = conn.execute(
                "SELECT * FROM admin_product_display_rules WHERE category=? ORDER BY base_position, product_id",
                (str(category).strip().lower(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM admin_product_display_rules ORDER BY category, base_position, product_id"
            ).fetchall()
    return {str(row["product_id"]): dict(row) for row in rows}


def sync_catalog_display_products(category: str, products: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Persist stable base positions for new products without touching old positions.

    Stock changes never modify base_position. Therefore a product temporarily pushed to
    the sold-out section automatically returns to its saved position after restock.
    """
    category = str(category or "other").strip().lower() or "other"
    ordered = sorted(
        products,
        key=lambda item: (
            int(item.get("display_order") or 999999),
            str(item.get("name") or "").lower(),
            str(item.get("id") or ""),
        ),
    )
    now = utc_now_iso()
    with connection() as conn:
        existing_rows = conn.execute(
            "SELECT * FROM admin_product_display_rules WHERE category=? ORDER BY base_position, product_id",
            (category,),
        ).fetchall()
        existing = {str(row["product_id"]): dict(row) for row in existing_rows}
        max_position = max((int(row["base_position"] or 0) for row in existing_rows), default=0)
        for product in ordered:
            product_id = str(product.get("id") or "").strip()
            if not product_id:
                continue
            current = existing.get(product_id)
            if current is None:
                max_position += 1
                any_row = conn.execute(
                    "SELECT is_visible FROM admin_product_display_rules WHERE product_id=?",
                    (product_id,),
                ).fetchone()
                preserved_visible = int(any_row["is_visible"]) if any_row else 1
                conn.execute(
                    """
                    INSERT INTO admin_product_display_rules(product_id,category,is_visible,base_position,updated_at)
                    VALUES (?,?,?,?,?)
                    ON CONFLICT(product_id) DO UPDATE SET
                        category=excluded.category,
                        base_position=excluded.base_position,
                        updated_at=excluded.updated_at
                    """,
                    (product_id, category, preserved_visible, max_position, now),
                )
            elif str(current.get("category") or "") != category:
                conn.execute(
                    "UPDATE admin_product_display_rules SET category=?,updated_at=? WHERE product_id=?",
                    (category, now, product_id),
                )
    return catalog_display_rule_map(category)


def save_catalog_display_config(
    *,
    category: str,
    display_mode: str,
    sort_strategy: str,
    page_size: int,
    max_visible: int,
    soldout_behavior: str,
    ordered_product_ids: list[str],
    visible_product_ids: set[str],
    pinned_product_ids: set[str],
) -> None:
    category = str(category or "other").strip().lower() or "other"
    if display_mode in {"hybrid", "auto"}:
        display_mode = "smart"
    display_mode = display_mode if display_mode in {"smart", "manual"} else "smart"
    sort_strategy = sort_strategy if sort_strategy in {
        "balanced", "best_selling", "stock", "price_low", "price_high", "name"
    } else "balanced"
    soldout_behavior = soldout_behavior if soldout_behavior in {"push_bottom", "hide", "keep"} else "push_bottom"
    page_size = max(1, min(12, int(page_size or 4)))
    max_visible = max(0, min(500, int(max_visible or 0)))
    now = utc_now_iso()

    clean_order: list[str] = []
    seen: set[str] = set()
    for raw in ordered_product_ids:
        product_id = str(raw or "").strip()
        if product_id and product_id not in seen:
            clean_order.append(product_id)
            seen.add(product_id)

    visible_product_ids = {str(value).strip() for value in visible_product_ids if str(value).strip()}
    pinned_product_ids = {str(value).strip() for value in pinned_product_ids if str(value).strip()}

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_catalog_display_settings(
                category,display_mode,sort_strategy,page_size,max_visible,soldout_behavior,updated_at
            ) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(category) DO UPDATE SET
                display_mode=excluded.display_mode,
                sort_strategy=excluded.sort_strategy,
                page_size=excluded.page_size,
                max_visible=excluded.max_visible,
                soldout_behavior=excluded.soldout_behavior,
                updated_at=excluded.updated_at
            """,
            (category, display_mode, sort_strategy, page_size, max_visible, soldout_behavior, now),
        )

        for index, product_id in enumerate(clean_order, start=1):
            current = conn.execute(
                "SELECT base_position FROM admin_product_display_rules WHERE product_id=?",
                (product_id,),
            ).fetchone()
            # Smart mode must not rewrite the user's manual fallback order every
            # time the dynamic rank changes. Manual mode is the only place where
            # drag/drop commits base_position.
            if display_mode == "manual":
                base_position = index
            else:
                base_position = int(current["base_position"] or index) if current else index

            conn.execute(
                """
                INSERT INTO admin_product_display_rules(
                    product_id,category,is_visible,is_pinned,base_position,updated_at
                ) VALUES (?,?,?,?,?,?)
                ON CONFLICT(product_id) DO UPDATE SET
                    category=excluded.category,
                    is_visible=excluded.is_visible,
                    is_pinned=excluded.is_pinned,
                    base_position=excluded.base_position,
                    updated_at=excluded.updated_at
                """,
                (
                    product_id,
                    category,
                    1 if product_id in visible_product_ids else 0,
                    1 if product_id in pinned_product_ids else 0,
                    base_position,
                    now,
                ),
            )


def catalog_product_sales_signals(product_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Batch-load real ranking signals for Catalog Display.

    These signals are intentionally deterministic: successful quantity sold in
    the last 7/30 days plus the existing HOT flag. No opaque AI score.
    """
    clean_ids = list(dict.fromkeys(str(value or "").strip() for value in product_ids if str(value or "").strip()))
    result = {
        product_id: {
            "sold_7d": 0,
            "sold_30d": 0,
            "last_sale_at": "",
            "is_hot": 0,
        }
        for product_id in clean_ids
    }
    if not clean_ids:
        return result

    cutoff_7 = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    cutoff_30 = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    id_marks = ",".join("?" for _ in clean_ids)
    status_marks = ",".join("?" for _ in COMPLETED_STATUSES)

    with connection() as conn:
        sales_rows = conn.execute(
            f"""
            SELECT product_id,
                   COALESCE(SUM(CASE WHEN created_at >= ? THEN quantity ELSE 0 END),0) sold_7d,
                   COALESCE(SUM(quantity),0) sold_30d,
                   MAX(created_at) last_sale_at
            FROM bot_orders
            WHERE lower(status) IN ({status_marks})
              AND product_id IN ({id_marks})
              AND created_at >= ?
            GROUP BY product_id
            """,
            (cutoff_7, *COMPLETED_STATUSES, *clean_ids, cutoff_30),
        ).fetchall()

        hot_rows = conn.execute(
            f"SELECT product_id FROM bot_hot_products WHERE product_id IN ({id_marks})",
            tuple(clean_ids),
        ).fetchall()

    for row in sales_rows:
        product_id = str(row["product_id"])
        if product_id in result:
            result[product_id].update({
                "sold_7d": int(row["sold_7d"] or 0),
                "sold_30d": int(row["sold_30d"] or 0),
                "last_sale_at": str(row["last_sale_at"] or ""),
            })
    for row in hot_rows:
        product_id = str(row["product_id"])
        if product_id in result:
            result[product_id]["is_hot"] = 1
    return result


def reset_catalog_display_order(category: str, products: list[dict[str, Any]]) -> None:
    """Reset manual positions to provider/default ordering; visibility is preserved."""
    category = str(category or "other").strip().lower() or "other"
    ordered = sorted(
        products,
        key=lambda item: (
            int(item.get("display_order") or 999999),
            str(item.get("name") or "").lower(),
            str(item.get("id") or ""),
        ),
    )
    existing = catalog_display_rule_map(category)
    now = utc_now_iso()
    with connection() as conn:
        for index, product in enumerate(ordered, start=1):
            product_id = str(product.get("id") or "").strip()
            if not product_id:
                continue
            visible = int(existing.get(product_id, {}).get("is_visible", 1))
            conn.execute(
                """
                INSERT INTO admin_product_display_rules(product_id,category,is_visible,base_position,updated_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(product_id) DO UPDATE SET
                    category=excluded.category,
                    base_position=excluded.base_position,
                    updated_at=excluded.updated_at
                """,
                (product_id, category, visible, index, now),
            )
