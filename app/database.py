from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import settings
from app.utils import utc_now_iso


def _connect() -> sqlite3.Connection:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        settings.database_path,
        timeout=30,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize_database() -> None:
    with connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS bot_users (
                telegram_id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                username TEXT,
                preferred_language TEXT NOT NULL DEFAULT '',
                balance_vnd INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT NOT NULL UNIQUE,
                telegram_id INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                slot_months INTEGER,
                customer_email TEXT,
                unit_price_vnd INTEGER NOT NULL,
                total_vnd INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT NOT NULL UNIQUE,
                provider TEXT NOT NULL DEFAULT 'taikhoan',
                external_product_id TEXT,
                external_variant_id TEXT,
                source_order_code TEXT,
                provider_order_ids TEXT,
                provider_status TEXT,
                delivery_text TEXT,
                error_text TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (telegram_id)
                    REFERENCES bot_users(telegram_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_bot_orders_user
                ON bot_orders(telegram_id, id DESC);

            CREATE INDEX IF NOT EXISTS idx_bot_orders_status
                ON bot_orders(status, id DESC);

            CREATE TABLE IF NOT EXISTS bot_hot_products (
                product_id TEXT PRIMARY KEY,
                position INTEGER NOT NULL DEFAULT 100,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_product_stock_state (
                product_id TEXT PRIMARY KEY,
                product_name TEXT NOT NULL,
                last_stock INTEGER NOT NULL DEFAULT 0,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                last_change_at TEXT
            );

            CREATE TABLE IF NOT EXISTS bot_product_stock_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                event_type TEXT NOT NULL,
                previous_stock INTEGER NOT NULL DEFAULT 0,
                current_stock INTEGER NOT NULL DEFAULT 0,
                delta INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_product_stock_events_product_time
                ON bot_product_stock_events(product_id, created_at DESC);

            CREATE INDEX IF NOT EXISTS idx_product_stock_events_type_time
                ON bot_product_stock_events(event_type, created_at DESC);

            CREATE TABLE IF NOT EXISTS bot_brand_icons (
                brand_slug TEXT PRIMARY KEY,
                custom_emoji_id TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_topup_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_code TEXT NOT NULL UNIQUE,
                telegram_id INTEGER NOT NULL,
                amount_vnd INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (telegram_id)
                    REFERENCES bot_users(telegram_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sepay_transactions (
                sepay_transaction_id TEXT PRIMARY KEY,
                request_code TEXT,
                telegram_id INTEGER,
                amount_vnd INTEGER NOT NULL,
                transfer_content TEXT,
                status TEXT NOT NULL,
                raw_payload TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sepay_transactions_request
                ON sepay_transactions(request_code);

            CREATE TABLE IF NOT EXISTS topup_approval_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_code TEXT NOT NULL,
                sepay_transaction_id TEXT,
                telegram_id INTEGER NOT NULL,
                amount_vnd INTEGER NOT NULL,
                approval_type TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_topup_approval_logs_created
                ON topup_approval_logs(id DESC);

            CREATE INDEX IF NOT EXISTS idx_topup_approval_logs_request
                ON topup_approval_logs(request_code, id DESC);

            CREATE TABLE IF NOT EXISTS bot_broadcast_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broadcast_type TEXT NOT NULL,
                product_id TEXT,
                product_name TEXT,
                message_text TEXT NOT NULL,
                sent_total INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_broadcast_targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broadcast_id INTEGER NOT NULL,
                telegram_id INTEGER NOT NULL,
                language_code TEXT NOT NULL DEFAULT 'vi',
                status TEXT NOT NULL DEFAULT 'queued',
                error_text TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (broadcast_id) REFERENCES bot_broadcast_logs(id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_broadcast_targets_broadcast
                ON bot_broadcast_targets(broadcast_id, id ASC);

            CREATE TABLE IF NOT EXISTS bot_auto_broadcast_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL UNIQUE,
                product_name TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                condition_type TEXT NOT NULL DEFAULT 'stock_increase',
                threshold_value INTEGER NOT NULL DEFAULT 1,
                delay_minutes INTEGER NOT NULL DEFAULT 0,
                cooldown_minutes INTEGER NOT NULL DEFAULT 180,
                audience TEXT NOT NULL DEFAULT 'all',
                active_days INTEGER NOT NULL DEFAULT 30,
                started_only INTEGER NOT NULL DEFAULT 1,
                cta_text TEXT NOT NULL DEFAULT 'Mua ngay',
                last_seen_stock INTEGER,
                last_trigger_stock INTEGER,
                last_delta INTEGER NOT NULL DEFAULT 0,
                pending_due_at TEXT,
                last_sent_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_auto_broadcast_enabled
                ON bot_auto_broadcast_rules(enabled, product_id);

            CREATE TABLE IF NOT EXISTS bot_content_templates (
                content_key TEXT NOT NULL,
                language_code TEXT NOT NULL,
                content TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (content_key, language_code)
            );
            """
        )

        user_columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(bot_users)').fetchall()}
        if 'preferred_language' not in user_columns:
            conn.execute("ALTER TABLE bot_users ADD COLUMN preferred_language TEXT NOT NULL DEFAULT ''")


        # Migration an toàn cho đơn hàng cũ khi bổ sung nhiều nguồn API.
        order_columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(bot_orders)').fetchall()}
        migrations = {
            'provider': "TEXT NOT NULL DEFAULT 'taikhoan'",
            'external_product_id': 'TEXT',
            'external_variant_id': 'TEXT',
            'provider_order_ids': 'TEXT',
            'provider_status': 'TEXT',
        }
        for column_name, definition in migrations.items():
            if column_name not in order_columns:
                conn.execute(f"ALTER TABLE bot_orders ADD COLUMN {column_name} {definition}")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_bot_orders_provider_status "
            "ON bot_orders(provider, status, id ASC)"
        )


def upsert_user(
    telegram_id: int,
    full_name: str,
    username: str | None,
    preferred_language: str | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_users (
                telegram_id,
                full_name,
                username,
                preferred_language,
                balance_vnd,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, COALESCE(?, ''), 0, ?, ?)
            ON CONFLICT(telegram_id)
            DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username,
                preferred_language = CASE WHEN excluded.preferred_language <> '' THEN excluded.preferred_language ELSE bot_users.preferred_language END,
                updated_at = excluded.updated_at
            """,
            (telegram_id, full_name, username, preferred_language, now, now),
        )

        row = conn.execute(
            "SELECT * FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

    return dict(row) if row else {}


def get_user(telegram_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
    return dict(row) if row else None


def add_balance(telegram_id: int, amount_vnd: int) -> int:
    amount_vnd = int(amount_vnd)

    with connection() as conn:
        row = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

        if not row:
            raise ValueError("Người dùng chưa từng mở bot bằng /start.")

        new_balance = int(row["balance_vnd"]) + amount_vnd

        if new_balance < 0:
            raise ValueError("Số dư sau thay đổi không được âm.")

        conn.execute(
            """
            UPDATE bot_users
            SET balance_vnd = ?, updated_at = ?
            WHERE telegram_id = ?
            """,
            (new_balance, utc_now_iso(), telegram_id),
        )

    return new_balance


def reserve_order_and_balance(
    *,
    order_code: str,
    telegram_id: int,
    product_id: str,
    product_name: str,
    quantity: int,
    slot_months: int | None,
    customer_email: str | None,
    unit_price_vnd: int,
    total_vnd: int,
    idempotency_key: str,
    provider: str = "taikhoan",
    external_product_id: str | None = None,
    external_variant_id: str | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()

    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")

        user = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

        if not user:
            raise ValueError("Không tìm thấy tài khoản khách hàng.")

        balance = int(user["balance_vnd"])
        if balance < total_vnd:
            missing = total_vnd - balance
            raise ValueError(
                f"Số dư không đủ. Cần nạp thêm {missing:,}đ.".replace(",", ".")
            )

        conn.execute(
            """
            UPDATE bot_users
            SET balance_vnd = balance_vnd - ?, updated_at = ?
            WHERE telegram_id = ?
            """,
            (total_vnd, now, telegram_id),
        )

        cursor = conn.execute(
            """
            INSERT INTO bot_orders (
                order_code, telegram_id, product_id, product_name,
                quantity, slot_months, customer_email,
                unit_price_vnd, total_vnd, status, idempotency_key,
                provider, external_product_id, external_variant_id,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'purchasing', ?, ?, ?, ?, ?, ?)
            """,
            (
                order_code, telegram_id, product_id, product_name,
                quantity, slot_months, customer_email,
                unit_price_vnd, total_vnd, idempotency_key,
                str(provider or "taikhoan"),
                external_product_id, external_variant_id,
                now, now,
            ),
        )

        order_id = int(cursor.lastrowid)
        row = conn.execute(
            "SELECT * FROM bot_orders WHERE id = ?",
            (order_id,),
        ).fetchone()

    return dict(row) if row else {}

def refund_order(order_id: int, reason: str) -> None:
    now = utc_now_iso()

    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")

        order = conn.execute(
            "SELECT * FROM bot_orders WHERE id = ?",
            (order_id,),
        ).fetchone()

        if not order or order["status"] in ("failed", "refunded"):
            return

        conn.execute(
            """
            UPDATE bot_users
            SET balance_vnd = balance_vnd + ?, updated_at = ?
            WHERE telegram_id = ?
            """,
            (
                int(order["total_vnd"]),
                now,
                int(order["telegram_id"]),
            ),
        )

        conn.execute(
            """
            UPDATE bot_orders
            SET status = 'failed',
                error_text = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (reason[:1500], now, order_id),
        )


def complete_order(
    order_id: int,
    *,
    status: str,
    source_order_code: str | None,
    delivery_text: str | None,
    provider_order_ids: str | None = None,
    provider_status: str | None = None,
    error_text: str | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            UPDATE bot_orders
            SET status = ?,
                source_order_code = COALESCE(?, source_order_code),
                provider_order_ids = COALESCE(?, provider_order_ids),
                provider_status = COALESCE(?, provider_status),
                delivery_text = COALESCE(?, delivery_text),
                error_text = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                source_order_code,
                provider_order_ids,
                provider_status,
                delivery_text,
                error_text,
                utc_now_iso(),
                order_id,
            ),
        )


def list_provider_pending_orders(provider: str, limit: int = 50) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM bot_orders
            WHERE provider = ?
              AND status IN ('purchasing', 'processing')
              AND provider_order_ids IS NOT NULL
              AND provider_order_ids <> ''
            ORDER BY id ASC
            LIMIT ?
            """,
            (str(provider), int(limit)),
        ).fetchall()
    return [dict(row) for row in rows]

def get_order(order_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM bot_orders WHERE id = ?",
            (order_id,),
        ).fetchone()
    return dict(row) if row else None


def list_user_orders(
    telegram_id: int,
    limit: int = 10,
) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM bot_orders
            WHERE telegram_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (telegram_id, limit),
        ).fetchall()

    return [dict(row) for row in rows]


def list_pending_orders(limit: int = 20) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM bot_orders
            WHERE status IN ('purchasing', 'processing')
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_effective_price(product_id: str) -> int | None:
    try:
        with connection() as conn:
            row = conn.execute(
                """
                SELECT effective_price_vnd
                FROM product_prices
                WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return None

    if not row or row["effective_price_vnd"] is None:
        return None

    return int(round(float(row["effective_price_vnd"])))


def list_hot_product_ids() -> list[str]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT product_id
            FROM bot_hot_products
            ORDER BY position ASC, created_at ASC
            """
        ).fetchall()
    return [str(row["product_id"]) for row in rows]


def add_hot_product(product_id: str, position: int = 100) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_hot_products (
                product_id,
                position,
                created_at
            )
            VALUES (?, ?, ?)
            ON CONFLICT(product_id)
            DO UPDATE SET position = excluded.position
            """,
            (product_id, position, utc_now_iso()),
        )


def remove_hot_product(product_id: str) -> None:
    with connection() as conn:
        conn.execute(
            "DELETE FROM bot_hot_products WHERE product_id = ?",
            (product_id,),
        )


def record_catalog_stock(products: list[dict[str, Any]]) -> None:
    """Ghi lại biến động tồn kho để tự học sản phẩm bán nhanh/restock nhanh.

    Chỉ tạo event khi số lượng thực sự thay đổi nên database không phình theo
    mỗi lần refresh catalog. Lần đầu nhìn thấy sản phẩm chỉ tạo state, không
    coi là một lần nhập hàng.
    """
    if not products:
        return

    now = utc_now_iso()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()

    with connection() as conn:
        for product in products:
            product_id = str(product.get("id") or "").strip()
            if not product_id:
                continue
            product_name = str(product.get("name") or "Sản phẩm").strip()
            current_stock = max(0, int(product.get("stock") or 0))

            row = conn.execute(
                """
                SELECT last_stock
                FROM bot_product_stock_state
                WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()

            if row is None:
                conn.execute(
                    """
                    INSERT INTO bot_product_stock_state (
                        product_id, product_name, last_stock,
                        first_seen_at, last_seen_at, last_change_at
                    )
                    VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    (product_id, product_name, current_stock, now, now),
                )
                continue

            previous_stock = max(0, int(row["last_stock"] or 0))
            if previous_stock == current_stock:
                conn.execute(
                    """
                    UPDATE bot_product_stock_state
                    SET product_name = ?, last_seen_at = ?
                    WHERE product_id = ?
                    """,
                    (product_name, now, product_id),
                )
                continue

            if current_stock > previous_stock:
                event_type = "restock"
                delta = current_stock - previous_stock
            else:
                event_type = "sold_out" if current_stock == 0 and previous_stock > 0 else "decrease"
                delta = previous_stock - current_stock

            conn.execute(
                """
                INSERT INTO bot_product_stock_events (
                    product_id, product_name, event_type,
                    previous_stock, current_stock, delta, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    product_id,
                    product_name,
                    event_type,
                    previous_stock,
                    current_stock,
                    max(0, int(delta)),
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE bot_product_stock_state
                SET product_name = ?, last_stock = ?,
                    last_seen_at = ?, last_change_at = ?
                WHERE product_id = ?
                """,
                (product_name, current_stock, now, now, product_id),
            )

        # Chỉ cần lịch sử gần đây cho hot ranking; giữ 45 ngày để đủ ngữ cảnh.
        conn.execute(
            "DELETE FROM bot_product_stock_events WHERE created_at < ?",
            (cutoff,),
        )


def get_product_hot_metrics(product_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Trả về tín hiệu demand gần đây cho smart hot ranking."""
    ids = [str(value).strip() for value in product_ids if str(value).strip()]
    if not ids:
        return {}

    placeholders = ",".join("?" for _ in ids)
    now = datetime.now(timezone.utc)
    cutoff_7d = (now - timedelta(days=7)).isoformat()
    cutoff_14d = (now - timedelta(days=14)).isoformat()

    metrics: dict[str, dict[str, Any]] = {
        product_id: {
            "decrease_units_7d": 0,
            "decrease_events_7d": 0,
            "restock_events_14d": 0,
            "sold_out_events_14d": 0,
            "fast_sellout_cycles_14d": 0,
            "completed_qty_14d": 0,
            "completed_orders_14d": 0,
            "last_activity_at": "",
        }
        for product_id in ids
    }

    with connection() as conn:
        event_rows = conn.execute(
            f"""
            SELECT
                product_id,
                SUM(CASE
                    WHEN event_type IN ('decrease', 'sold_out')
                     AND created_at >= ? THEN delta ELSE 0 END
                ) AS decrease_units_7d,
                SUM(CASE
                    WHEN event_type IN ('decrease', 'sold_out')
                     AND created_at >= ? THEN 1 ELSE 0 END
                ) AS decrease_events_7d,
                SUM(CASE
                    WHEN event_type = 'restock' AND created_at >= ? THEN 1 ELSE 0 END
                ) AS restock_events_14d,
                SUM(CASE
                    WHEN event_type = 'sold_out' AND created_at >= ? THEN 1 ELSE 0 END
                ) AS sold_out_events_14d,
                MAX(created_at) AS last_activity_at
            FROM bot_product_stock_events
            WHERE product_id IN ({placeholders})
              AND created_at >= ?
            GROUP BY product_id
            """,
            (cutoff_7d, cutoff_7d, cutoff_14d, cutoff_14d, *ids, cutoff_14d),
        ).fetchall()

        for row in event_rows:
            product_id = str(row["product_id"])
            if product_id not in metrics:
                continue
            metrics[product_id].update(
                {
                    "decrease_units_7d": int(row["decrease_units_7d"] or 0),
                    "decrease_events_7d": int(row["decrease_events_7d"] or 0),
                    "restock_events_14d": int(row["restock_events_14d"] or 0),
                    "sold_out_events_14d": int(row["sold_out_events_14d"] or 0),
                    "last_activity_at": str(row["last_activity_at"] or ""),
                }
            )

        # Xác định chu kỳ "vừa nhập lại đã hết". Đây là tín hiệu hot mạnh hơn
        # việc tồn kho chỉ giảm đơn thuần. Cửa sổ 72h đủ rộng cho catalog local
        # không phải lúc nào cũng được refresh liên tục.
        cycle_rows = conn.execute(
            f"""
            SELECT product_id, event_type, created_at
            FROM bot_product_stock_events
            WHERE product_id IN ({placeholders})
              AND created_at >= ?
              AND event_type IN ('restock', 'sold_out')
            ORDER BY product_id ASC, created_at ASC, id ASC
            """,
            (*ids, cutoff_14d),
        ).fetchall()
        last_restock: dict[str, datetime] = {}
        for row in cycle_rows:
            product_id = str(row["product_id"])
            raw_time = str(row["created_at"] or "")
            try:
                event_time = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=timezone.utc)
            except ValueError:
                continue

            if str(row["event_type"]) == "restock":
                last_restock[product_id] = event_time
                continue

            restocked_at = last_restock.get(product_id)
            if not restocked_at:
                continue
            elapsed = event_time - restocked_at
            if timedelta(0) <= elapsed <= timedelta(hours=72):
                metrics[product_id]["fast_sellout_cycles_14d"] += 1
                last_restock.pop(product_id, None)

        order_rows = conn.execute(
            f"""
            SELECT
                product_id,
                COUNT(*) AS completed_orders_14d,
                COALESCE(SUM(quantity), 0) AS completed_qty_14d,
                MAX(updated_at) AS last_order_at
            FROM bot_orders
            WHERE product_id IN ({placeholders})
              AND status = 'completed'
              AND updated_at >= ?
            GROUP BY product_id
            """,
            (*ids, cutoff_14d),
        ).fetchall()

        for row in order_rows:
            product_id = str(row["product_id"])
            if product_id not in metrics:
                continue
            item = metrics[product_id]
            item["completed_orders_14d"] = int(row["completed_orders_14d"] or 0)
            item["completed_qty_14d"] = int(row["completed_qty_14d"] or 0)
            last_order_at = str(row["last_order_at"] or "")
            if last_order_at > str(item.get("last_activity_at") or ""):
                item["last_activity_at"] = last_order_at

    return metrics


def create_topup_request(
    request_code: str,
    telegram_id: int,
    amount_vnd: int,
) -> dict[str, Any]:
    """Tạo yêu cầu nạp hoặc tái sử dụng yêu cầu giống nhau trong 30 phút.

    Điều này tránh việc khách bấm nhiều lần tạo ra nhiều mã chuyển khoản trùng ý.
    """

    now = utc_now_iso()
    cutoff = (
        datetime.now(timezone.utc) - timedelta(minutes=30)
    ).isoformat()

    with connection() as conn:
        existing = conn.execute(
            """
            SELECT *
            FROM bot_topup_requests
            WHERE telegram_id = ?
              AND amount_vnd = ?
              AND status = 'pending'
              AND created_at >= ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (telegram_id, amount_vnd, cutoff),
        ).fetchone()

        if existing:
            return dict(existing)

        cursor = conn.execute(
            """
            INSERT INTO bot_topup_requests (
                request_code,
                telegram_id,
                amount_vnd,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, 'pending', ?, ?)
            """,
            (request_code, telegram_id, amount_vnd, now, now),
        )

        row = conn.execute(
            "SELECT * FROM bot_topup_requests WHERE id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()

    return dict(row) if row else {}


def _record_topup_approval(
    conn: sqlite3.Connection,
    *,
    request_code: str,
    sepay_transaction_id: str = "",
    telegram_id: int,
    amount_vnd: int,
    approval_type: str,
    note: str = "",
    created_at: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO topup_approval_logs (
            request_code, sepay_transaction_id, telegram_id,
            amount_vnd, approval_type, note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(request_code or "").strip().upper(),
            str(sepay_transaction_id or "").strip() or None,
            int(telegram_id),
            int(amount_vnd),
            str(approval_type or "manual").strip(),
            str(note or "").strip(),
            created_at or utc_now_iso(),
        ),
    )


def mark_topup_paid(
    request_code: str,
    *,
    approval_source: str = "manual",
    note: str = "",
) -> dict[str, Any]:
    """Duyệt yêu cầu nạp theo mã.

    Nếu SePay đã ghi nhận một giao dịch đang chờ duyệt, thao tác này đồng thời
    chuyển giao dịch đó sang credited. Nếu chưa có giao dịch SePay, đây vẫn là
    thao tác duyệt thủ công tương thích với lệnh admin cũ.
    """
    now = utc_now_iso()
    code = str(request_code or "").strip().upper()

    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")

        request = conn.execute(
            "SELECT * FROM bot_topup_requests WHERE request_code = ?",
            (code,),
        ).fetchone()
        if not request:
            raise ValueError("Không tìm thấy yêu cầu nạp tiền.")

        pending_tx = conn.execute(
            """
            SELECT * FROM sepay_transactions
            WHERE request_code = ? AND status = 'pending_approval'
            ORDER BY created_at ASC LIMIT 1
            """,
            (code,),
        ).fetchone()

        if request["status"] != "paid":
            conn.execute(
                "UPDATE bot_users SET balance_vnd = balance_vnd + ?, updated_at = ? WHERE telegram_id = ?",
                (int(request["amount_vnd"]), now, int(request["telegram_id"])),
            )
            conn.execute(
                "UPDATE bot_topup_requests SET status = 'paid', updated_at = ? WHERE request_code = ?",
                (now, code),
            )
            if pending_tx:
                conn.execute(
                    "UPDATE sepay_transactions SET status='credited' WHERE sepay_transaction_id=?",
                    (str(pending_tx["sepay_transaction_id"]),),
                )
                conn.execute(
                    """
                    UPDATE sepay_transactions
                    SET status='request_already_paid'
                    WHERE request_code=? AND status='pending_approval'
                      AND sepay_transaction_id<>?
                    """,
                    (code, str(pending_tx["sepay_transaction_id"])),
                )

            _record_topup_approval(
                conn,
                request_code=code,
                sepay_transaction_id=str(pending_tx["sepay_transaction_id"]) if pending_tx else "",
                telegram_id=int(request["telegram_id"]),
                amount_vnd=int(request["amount_vnd"]),
                approval_type=("sepay_verified" if pending_tx else str(approval_source or "manual")),
                note=note,
                created_at=now,
            )

        user = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id = ?",
            (int(request["telegram_id"]),),
        ).fetchone()

    return {
        **dict(request),
        "status": "paid",
        "sepay_transaction_id": str(pending_tx["sepay_transaction_id"]) if pending_tx else "",
        "new_balance": int(user["balance_vnd"]) if user else 0,
    }


def approve_sepay_payment(sepay_transaction_id: str) -> dict[str, Any]:
    """Duyệt một giao dịch SePay đang chờ và cộng tiền đúng một lần."""
    transaction_id = str(sepay_transaction_id or "").strip()
    if not transaction_id:
        raise ValueError("Thiếu mã giao dịch SePay.")
    now = utc_now_iso()

    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        tx = conn.execute(
            "SELECT * FROM sepay_transactions WHERE sepay_transaction_id=?",
            (transaction_id,),
        ).fetchone()
        if not tx:
            raise ValueError("Không tìm thấy giao dịch cần duyệt.")
        if str(tx["status"]) == "credited":
            user = conn.execute(
                "SELECT balance_vnd FROM bot_users WHERE telegram_id=?",
                (int(tx["telegram_id"]),),
            ).fetchone()
            return {
                **dict(tx),
                "result": "credited",
                "duplicate": True,
                "new_balance": int(user["balance_vnd"] or 0) if user else 0,
            }
        if str(tx["status"]) != "pending_approval":
            raise ValueError("Giao dịch này không ở trạng thái chờ duyệt.")

        code = str(tx["request_code"] or "").upper()
        topup = conn.execute(
            "SELECT * FROM bot_topup_requests WHERE request_code=?",
            (code,),
        ).fetchone()
        if not topup:
            raise ValueError("Không tìm thấy yêu cầu nạp tương ứng.")
        if str(topup["status"]) == "paid":
            conn.execute(
                "UPDATE sepay_transactions SET status='request_already_paid' WHERE sepay_transaction_id=?",
                (transaction_id,),
            )
            raise ValueError("Mã nạp này đã được duyệt trước đó.")

        telegram_id = int(topup["telegram_id"])
        amount = int(tx["amount_vnd"])
        expected = int(topup["amount_vnd"])
        if amount != expected:
            conn.execute(
                "UPDATE sepay_transactions SET status='amount_mismatch' WHERE sepay_transaction_id=?",
                (transaction_id,),
            )
            raise ValueError("Số tiền nhận không còn khớp với yêu cầu nạp.")

        user = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id=?",
            (telegram_id,),
        ).fetchone()
        if not user:
            raise ValueError("Không tìm thấy user của yêu cầu nạp.")
        new_balance = int(user["balance_vnd"] or 0) + amount
        conn.execute(
            "UPDATE bot_users SET balance_vnd=?, updated_at=? WHERE telegram_id=?",
            (new_balance, now, telegram_id),
        )
        conn.execute(
            "UPDATE bot_topup_requests SET status='paid', updated_at=? WHERE request_code=?",
            (now, code),
        )
        conn.execute(
            "UPDATE sepay_transactions SET status='credited' WHERE sepay_transaction_id=?",
            (transaction_id,),
        )
        conn.execute(
            """
            UPDATE sepay_transactions SET status='request_already_paid'
            WHERE request_code=? AND status='pending_approval'
              AND sepay_transaction_id<>?
            """,
            (code, transaction_id),
        )
        _record_topup_approval(
            conn,
            request_code=code,
            sepay_transaction_id=transaction_id,
            telegram_id=telegram_id,
            amount_vnd=amount,
            approval_type="sepay_verified",
            note="Duyệt từ hàng chờ SePay",
            created_at=now,
        )

    return {
        "result": "credited",
        "duplicate": False,
        "sepay_transaction_id": transaction_id,
        "telegram_id": telegram_id,
        "request_code": code,
        "amount_vnd": amount,
        "new_balance": new_balance,
    }


def get_brand_icon_map() -> dict[str, str]:
    """Lấy custom emoji đã cấu hình cho từng hãng."""
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT brand_slug, custom_emoji_id
            FROM bot_brand_icons
            ORDER BY brand_slug ASC
            """
        ).fetchall()

    return {
        str(row["brand_slug"]): str(row["custom_emoji_id"])
        for row in rows
    }


def set_brand_icon(brand_slug: str, custom_emoji_id: str) -> None:
    brand_slug = str(brand_slug or "").strip().lower()
    custom_emoji_id = str(custom_emoji_id or "").strip()

    if not brand_slug or not custom_emoji_id:
        raise ValueError("Thiếu slug hãng hoặc custom emoji ID.")

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_brand_icons (
                brand_slug,
                custom_emoji_id,
                updated_at
            )
            VALUES (?, ?, ?)
            ON CONFLICT(brand_slug)
            DO UPDATE SET
                custom_emoji_id = excluded.custom_emoji_id,
                updated_at = excluded.updated_at
            """,
            (brand_slug, custom_emoji_id, utc_now_iso()),
        )


def remove_brand_icon(brand_slug: str) -> bool:
    with connection() as conn:
        cursor = conn.execute(
            "DELETE FROM bot_brand_icons WHERE brand_slug = ?",
            (str(brand_slug or "").strip().lower(),),
        )
    return cursor.rowcount > 0


def _sepay_auto_approve_enabled(conn: sqlite3.Connection) -> bool:
    """Đọc setting trực tiếp, mặc định OFF nếu admin migration chưa chạy."""
    try:
        row = conn.execute(
            "SELECT setting_value FROM admin_settings WHERE setting_key=?",
            ("sepay_auto_approve",),
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    if not row:
        return False
    return str(row["setting_value"] or "").strip().lower() in {
        "1", "true", "yes", "on", "enabled", "enable"
    }


def process_sepay_payment(
    *,
    sepay_transaction_id: str,
    request_code: str,
    amount_vnd: int,
    transfer_content: str,
    raw_payload: str,
) -> dict[str, Any]:
    """Ghi nhận giao dịch SePay theo chế độ duyệt đang cấu hình.

    Auto OFF: giao dịch hợp lệ vào ``pending_approval``.
    Auto ON: giao dịch hợp lệ được cộng ví nguyên tử và lưu ``credited``.
    Transaction ID luôn là idempotency key, nên không thể cộng trùng.
    """
    transaction_id = str(sepay_transaction_id).strip()
    code = str(request_code).strip().upper()
    amount = int(amount_vnd)
    now = utc_now_iso()

    if not transaction_id:
        raise ValueError("Thiếu mã giao dịch SePay.")

    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = conn.execute(
            "SELECT * FROM sepay_transactions WHERE sepay_transaction_id = ?",
            (transaction_id,),
        ).fetchone()
        if duplicate:
            return {"result": "duplicate", **dict(duplicate)}

        topup = conn.execute(
            "SELECT * FROM bot_topup_requests WHERE request_code = ?",
            (code,),
        ).fetchone()
        if not topup:
            conn.execute(
                """
                INSERT INTO sepay_transactions (
                    sepay_transaction_id, request_code, telegram_id,
                    amount_vnd, transfer_content, status, raw_payload, created_at
                ) VALUES (?, ?, NULL, ?, ?, 'unmatched', ?, ?)
                """,
                (transaction_id, code or None, amount, transfer_content, raw_payload, now),
            )
            return {"result": "unmatched", "request_code": code}

        telegram_id = int(topup["telegram_id"])
        expected_amount = int(topup["amount_vnd"])
        topup_status = str(topup["status"])

        if topup_status == "paid":
            conn.execute(
                """
                INSERT INTO sepay_transactions (
                    sepay_transaction_id, request_code, telegram_id,
                    amount_vnd, transfer_content, status, raw_payload, created_at
                ) VALUES (?, ?, ?, ?, ?, 'request_already_paid', ?, ?)
                """,
                (transaction_id, code, telegram_id, amount, transfer_content, raw_payload, now),
            )
            return {"result": "request_already_paid", "telegram_id": telegram_id, "request_code": code}

        if amount != expected_amount:
            conn.execute(
                """
                INSERT INTO sepay_transactions (
                    sepay_transaction_id, request_code, telegram_id,
                    amount_vnd, transfer_content, status, raw_payload, created_at
                ) VALUES (?, ?, ?, ?, ?, 'amount_mismatch', ?, ?)
                """,
                (transaction_id, code, telegram_id, amount, transfer_content, raw_payload, now),
            )
            return {
                "result": "amount_mismatch",
                "telegram_id": telegram_id,
                "request_code": code,
                "expected_amount": expected_amount,
                "received_amount": amount,
            }

        if topup_status == "pending_approval":
            conn.execute(
                """
                INSERT INTO sepay_transactions (
                    sepay_transaction_id, request_code, telegram_id,
                    amount_vnd, transfer_content, status, raw_payload, created_at
                ) VALUES (?, ?, ?, ?, ?, 'request_pending_approval', ?, ?)
                """,
                (transaction_id, code, telegram_id, amount, transfer_content, raw_payload, now),
            )
            return {"result": "request_pending_approval", "telegram_id": telegram_id, "request_code": code}

        user = conn.execute(
            "SELECT balance_vnd FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        if not user:
            raise ValueError("Không tìm thấy người dùng của yêu cầu nạp.")

        current_balance = int(user["balance_vnd"] or 0)
        auto_approve = _sepay_auto_approve_enabled(conn)

        if auto_approve:
            new_balance = current_balance + amount
            conn.execute(
                "UPDATE bot_users SET balance_vnd=?, updated_at=? WHERE telegram_id=?",
                (new_balance, now, telegram_id),
            )
            conn.execute(
                "UPDATE bot_topup_requests SET status='paid', updated_at=? WHERE request_code=?",
                (now, code),
            )
            conn.execute(
                """
                INSERT INTO sepay_transactions (
                    sepay_transaction_id, request_code, telegram_id,
                    amount_vnd, transfer_content, status, raw_payload, created_at
                ) VALUES (?, ?, ?, ?, ?, 'credited', ?, ?)
                """,
                (transaction_id, code, telegram_id, amount, transfer_content, raw_payload, now),
            )
            _record_topup_approval(
                conn,
                request_code=code,
                sepay_transaction_id=transaction_id,
                telegram_id=telegram_id,
                amount_vnd=amount,
                approval_type="auto_sepay",
                note="Auto duyệt SePay",
                created_at=now,
            )
            return {
                "result": "credited",
                "telegram_id": telegram_id,
                "request_code": code,
                "amount_vnd": amount,
                "current_balance": current_balance,
                "new_balance": new_balance,
                "duplicate": False,
                "auto_approved": True,
                "sepay_transaction_id": transaction_id,
            }

        conn.execute(
            "UPDATE bot_topup_requests SET status='pending_approval', updated_at=? WHERE request_code=?",
            (now, code),
        )
        conn.execute(
            """
            INSERT INTO sepay_transactions (
                sepay_transaction_id, request_code, telegram_id,
                amount_vnd, transfer_content, status, raw_payload, created_at
            ) VALUES (?, ?, ?, ?, ?, 'pending_approval', ?, ?)
            """,
            (transaction_id, code, telegram_id, amount, transfer_content, raw_payload, now),
        )

    return {
        "result": "pending_approval",
        "telegram_id": telegram_id,
        "request_code": code,
        "amount_vnd": amount,
        "current_balance": current_balance,
        "duplicate": False,
        "auto_approved": False,
        "sepay_transaction_id": transaction_id,
    }

VALID_LANGUAGES = {"vi", "en", "zh"}


def set_user_language(telegram_id: int, language_code: str) -> None:
    language_code = str(language_code or "vi").strip().lower()
    if language_code not in VALID_LANGUAGES:
        language_code = "vi"

    with connection() as conn:
        conn.execute(
            """
            UPDATE bot_users
            SET preferred_language = ?, updated_at = ?
            WHERE telegram_id = ?
            """,
            (language_code, utc_now_iso(), telegram_id),
        )


def get_user_language(telegram_id: int) -> str:
    row = get_user(telegram_id)
    if not row:
        return "vi"
    value = str(row.get("preferred_language") or "vi").lower()
    return value if value in VALID_LANGUAGES else "vi"


def list_all_users() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT telegram_id, full_name, username, preferred_language, balance_vnd, created_at, updated_at
            FROM bot_users
            ORDER BY telegram_id ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def create_broadcast_log(
    *,
    broadcast_type: str,
    message_text: str,
    product_id: str | None = None,
    product_name: str | None = None,
    sent_total: int = 0,
) -> int:
    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO bot_broadcast_logs (
                broadcast_type, product_id, product_name, message_text, sent_total, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (broadcast_type, product_id, product_name, message_text, int(sent_total), utc_now_iso()),
        )
        return int(cursor.lastrowid)


def log_broadcast_target(
    *,
    broadcast_id: int,
    telegram_id: int,
    language_code: str,
    status: str,
    error_text: str | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_broadcast_targets (
                broadcast_id, telegram_id, language_code, status, error_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (broadcast_id, telegram_id, language_code, status, error_text, utc_now_iso()),
        )


def recent_broadcasts(limit: int = 6) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM bot_broadcast_logs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def hot_product_id_set() -> set[str]:
    return set(list_hot_product_ids())


def get_bot_content(content_key: str, language_code: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM bot_content_templates WHERE content_key = ? AND language_code = ?",
            (str(content_key), str(language_code)),
        ).fetchone()
    return dict(row) if row else None


def list_bot_contents() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM bot_content_templates ORDER BY content_key, language_code"
        ).fetchall()
    return [dict(row) for row in rows]


def save_bot_content(content_key: str, language_code: str, content: str, enabled: bool = True) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_content_templates (content_key, language_code, content, enabled, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(content_key, language_code) DO UPDATE SET
                content = excluded.content,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (str(content_key), str(language_code), str(content), 1 if enabled else 0, utc_now_iso()),
        )


def reset_bot_content(content_key: str, language_code: str) -> None:
    with connection() as conn:
        conn.execute(
            "DELETE FROM bot_content_templates WHERE content_key = ? AND language_code = ?",
            (str(content_key), str(language_code)),
        )


def get_auto_broadcast_rule(product_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM bot_auto_broadcast_rules WHERE product_id = ?",
            (str(product_id),),
        ).fetchone()
    return dict(row) if row else None


def list_auto_broadcast_rules(*, enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM bot_auto_broadcast_rules"
    params: tuple[Any, ...] = ()
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY id ASC"
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def save_auto_broadcast_rule(
    *,
    product_id: str,
    product_name: str,
    enabled: bool,
    condition_type: str,
    threshold_value: int,
    delay_minutes: int,
    cooldown_minutes: int,
    audience: str = "all",
    active_days: int = 30,
    started_only: bool = True,
    cta_text: str = "Mua ngay",
) -> dict[str, Any]:
    now = utc_now_iso()
    condition_type = str(condition_type or "stock_increase")
    if condition_type not in {"stock_increase", "stock_gte"}:
        condition_type = "stock_increase"
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_auto_broadcast_rules (
                product_id, product_name, enabled, condition_type, threshold_value,
                delay_minutes, cooldown_minutes, audience, active_days, started_only,
                cta_text, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id) DO UPDATE SET
                product_name = excluded.product_name,
                enabled = excluded.enabled,
                condition_type = excluded.condition_type,
                threshold_value = excluded.threshold_value,
                delay_minutes = excluded.delay_minutes,
                cooldown_minutes = excluded.cooldown_minutes,
                audience = excluded.audience,
                active_days = excluded.active_days,
                started_only = excluded.started_only,
                cta_text = excluded.cta_text,
                updated_at = excluded.updated_at
            """,
            (
                str(product_id), str(product_name), 1 if enabled else 0, condition_type,
                max(0, int(threshold_value)), max(0, int(delay_minutes)),
                max(0, int(cooldown_minutes)), str(audience or "all"),
                max(1, int(active_days)), 1 if started_only else 0,
                str(cta_text or "Mua ngay"), now, now,
            ),
        )
    return get_auto_broadcast_rule(product_id) or {}


def update_auto_broadcast_runtime(
    product_id: str,
    *,
    last_seen_stock: int | None = None,
    last_trigger_stock: int | None = None,
    last_delta: int | None = None,
    pending_due_at: str | None | object = ...,
    last_sent_at: str | None | object = ...,
) -> None:
    fields: list[str] = []
    values: list[Any] = []
    if last_seen_stock is not None:
        fields.append("last_seen_stock = ?")
        values.append(int(last_seen_stock))
    if last_trigger_stock is not None:
        fields.append("last_trigger_stock = ?")
        values.append(int(last_trigger_stock))
    if last_delta is not None:
        fields.append("last_delta = ?")
        values.append(int(last_delta))
    if pending_due_at is not ...:
        fields.append("pending_due_at = ?")
        values.append(pending_due_at)
    if last_sent_at is not ...:
        fields.append("last_sent_at = ?")
        values.append(last_sent_at)
    if not fields:
        return
    fields.append("updated_at = ?")
    values.append(utc_now_iso())
    values.append(str(product_id))
    with connection() as conn:
        conn.execute(
            f"UPDATE bot_auto_broadcast_rules SET {', '.join(fields)} WHERE product_id = ?",
            tuple(values),
        )


def disable_auto_broadcast_rule(product_id: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE bot_auto_broadcast_rules SET enabled = 0, pending_due_at = NULL, updated_at = ? WHERE product_id = ?",
            (utc_now_iso(), str(product_id)),
        )
