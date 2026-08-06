import math
import time
import os
import sqlite3
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env", encoding="utf-8-sig")

_db_value = Path(os.getenv("DATABASE_PATH", "data/shop.db"))
DATABASE_PATH = _db_value if _db_value.is_absolute() else PROJECT_DIR / _db_value

DEFAULT_USD_TO_VND_RATE = int(
    os.getenv("USD_TO_VND_RATE", "27000")
)

DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

VALID_MODES = {
    "smart_auto",
    "fixed_profit",
    "percent",
    "manual",
    "marketing_999",
}


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=20,
    )
    connection.row_factory = sqlite3.Row
    return connection


def table_columns(
    connection: sqlite3.Connection,
    table_name: str,
) -> set[str]:
    rows = connection.execute(
        f"PRAGMA table_info({table_name})"
    ).fetchall()

    return {str(row["name"]) for row in rows}


def add_column_if_missing(
    connection: sqlite3.Connection,
    table_name: str,
    column_name: str,
    column_definition: str,
) -> None:
    columns = table_columns(connection, table_name)

    if column_name not in columns:
        connection.execute(
            f"""
            ALTER TABLE {table_name}
            ADD COLUMN {column_name} {column_definition}
            """
        )


def initialize_database() -> None:
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS product_prices (
                product_id TEXT PRIMARY KEY,
                product_name TEXT NOT NULL,
                source_price_usd REAL NOT NULL DEFAULT 0,
                calculated_price_vnd INTEGER NOT NULL DEFAULT 0,
                manual_price_vnd INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # Migration an toàn cho database cũ
        add_column_if_missing(
            connection,
            "product_prices",
            "source_price_vnd",
            "INTEGER NOT NULL DEFAULT 0",
        )

        add_column_if_missing(
            connection,
            "product_prices",
            "pricing_mode",
            "TEXT NOT NULL DEFAULT 'smart_auto'",
        )

        add_column_if_missing(
            connection,
            "product_prices",
            "fixed_profit_vnd",
            "INTEGER",
        )

        add_column_if_missing(
            connection,
            "product_prices",
            "profit_percent",
            "REAL",
        )

        add_column_if_missing(
            connection,
            "product_prices",
            "effective_price_vnd",
            "INTEGER NOT NULL DEFAULT 0",
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS pricing_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        connection.execute(
            """
            INSERT OR IGNORE INTO pricing_settings (
                setting_key,
                setting_value
            )
            VALUES (
                'usd_to_vnd_rate',
                ?
            )
            """,
            (str(DEFAULT_USD_TO_VND_RATE),),
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS smart_pricing_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_name TEXT NOT NULL,
                min_cost_vnd INTEGER NOT NULL,
                max_cost_vnd INTEGER,
                profit_type TEXT NOT NULL,
                profit_value REAL NOT NULL,
                minimum_profit_vnd INTEGER NOT NULL DEFAULT 0,
                round_to_vnd INTEGER NOT NULL DEFAULT 1000,
                sort_order INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )

        rule_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM smart_pricing_rules
            """
        ).fetchone()["total"]

        if rule_count == 0:
            default_rules = [
                (
                    "Sản phẩm giá thấp",
                    0,
                    30000,
                    "fixed",
                    10000,
                    10000,
                    1000,
                    1,
                ),
                (
                    "Sản phẩm giá vừa",
                    30001,
                    100000,
                    "percent",
                    25,
                    15000,
                    1000,
                    2,
                ),
                (
                    "Sản phẩm giá cao",
                    100001,
                    300000,
                    "percent",
                    18,
                    25000,
                    5000,
                    3,
                ),
                (
                    "Sản phẩm giá rất cao",
                    300001,
                    None,
                    "percent",
                    12,
                    40000,
                    10000,
                    4,
                ),
            ]

            connection.executemany(
                """
                INSERT INTO smart_pricing_rules (
                    rule_name,
                    min_cost_vnd,
                    max_cost_vnd,
                    profit_type,
                    profit_value,
                    minimum_profit_vnd,
                    round_to_vnd,
                    sort_order
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                default_rules,
            )


def format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + "đ"


def round_up(
    amount: float,
    round_to_vnd: int,
) -> int:
    if round_to_vnd <= 0:
        round_to_vnd = 1000

    return int(
        math.ceil(amount / round_to_vnd)
        * round_to_vnd
    )


_PRICING_CACHE_TTL_SECONDS = 5.0
_usd_rate_cache: tuple[int, float] | None = None
_smart_rules_cache: tuple[list[dict[str, Any]], float] | None = None


def invalidate_pricing_caches() -> None:
    global _usd_rate_cache, _smart_rules_cache
    _usd_rate_cache = None
    _smart_rules_cache = None


def get_usd_to_vnd_rate() -> int:
    global _usd_rate_cache
    now = time.monotonic()
    if _usd_rate_cache and now < _usd_rate_cache[1]:
        return int(_usd_rate_cache[0])

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT setting_value
            FROM pricing_settings
            WHERE setting_key = 'usd_to_vnd_rate'
            """
        ).fetchone()

    value = DEFAULT_USD_TO_VND_RATE
    if row is not None:
        try:
            value = int(row["setting_value"])
        except (TypeError, ValueError):
            value = DEFAULT_USD_TO_VND_RATE
    _usd_rate_cache = (int(value), now + _PRICING_CACHE_TTL_SECONDS)
    return int(value)

def set_usd_to_vnd_rate(rate: int) -> None:
    if rate <= 0:
        raise ValueError("Tỷ giá phải lớn hơn 0.")

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO pricing_settings (
                setting_key,
                setting_value,
                updated_at
            )
            VALUES (
                'usd_to_vnd_rate',
                ?,
                CURRENT_TIMESTAMP
            )
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = CURRENT_TIMESTAMP
            """,
            (str(rate),),
        )
    invalidate_pricing_caches()


def convert_usd_to_vnd(
    source_price_usd: float,
) -> int:
    rate = get_usd_to_vnd_rate()

    return int(
        round(float(source_price_usd) * rate)
    )


def get_smart_rules() -> list[dict[str, Any]]:
    global _smart_rules_cache
    now = time.monotonic()
    if _smart_rules_cache and now < _smart_rules_cache[1]:
        # Return shallow copies so callers cannot mutate the cached rows.
        return [dict(row) for row in _smart_rules_cache[0]]

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM smart_pricing_rules
            WHERE enabled = 1
            ORDER BY sort_order ASC
            """
        ).fetchall()

    result = [dict(row) for row in rows]
    _smart_rules_cache = (result, now + _PRICING_CACHE_TTL_SECONDS)
    return [dict(row) for row in result]

def calculate_smart_price(
    source_price_vnd: int,
) -> int:
    rules = get_smart_rules()

    for rule in rules:
        minimum = int(rule["min_cost_vnd"])
        maximum = rule["max_cost_vnd"]

        in_range = (
            source_price_vnd >= minimum
            and (
                maximum is None
                or source_price_vnd <= int(maximum)
            )
        )

        if not in_range:
            continue

        profit_type = str(rule["profit_type"])
        profit_value = float(rule["profit_value"])
        minimum_profit = int(
            rule["minimum_profit_vnd"]
        )

        if profit_type == "fixed":
            profit = int(profit_value)
        else:
            profit = int(
                source_price_vnd
                * profit_value
                / 100
            )

        profit = max(
            profit,
            minimum_profit,
        )

        raw_sale_price = (
            source_price_vnd
            + profit
        )

        return round_up(
            raw_sale_price,
            int(rule["round_to_vnd"]),
        )

    # Fallback nếu không có rule phù hợp
    return round_up(
        source_price_vnd + 10000,
        1000,
    )


def calculate_effective_price(
    source_price_vnd: int,
    pricing_mode: str,
    manual_price_vnd: int | None = None,
    fixed_profit_vnd: int | None = None,
    profit_percent: float | None = None,
) -> int:
    if pricing_mode == "manual":
        if manual_price_vnd is None:
            return calculate_smart_price(
                source_price_vnd
            )

        return int(manual_price_vnd)

    if pricing_mode == "fixed_profit":
        # Fixed profit means an exact VND delta above source cost.
        # Do not round the resulting sale price, otherwise a source like
        # 82.999đ + 5.000đ becomes 88.000đ and the real profit is 5.001đ.
        profit = int(fixed_profit_vnd or 0)
        return int(source_price_vnd + profit)

    if pricing_mode == "percent":
        percent = float(profit_percent or 0)

        raw_price = source_price_vnd * (
            1 + percent / 100
        )

        return round_up(
            raw_price,
            1000,
        )

    if pricing_mode == "marketing_999":
        # Psychological pricing: reuse Smart Auto's safe price, then move
        # down exactly 1 VND so rounded prices end with .999.
        # Examples: 70.000 -> 69.999, 100.000 -> 99.999.
        smart_price = calculate_smart_price(source_price_vnd)
        return max(source_price_vnd, int(smart_price) - 1)

    return calculate_smart_price(
        source_price_vnd
    )


def save_product_snapshot(
    product_id: str,
    product_name: str,
    source_price_usd: float,
    calculated_price_vnd: int | None = None,
) -> int:
    source_price_vnd = convert_usd_to_vnd(
        source_price_usd
    )

    with get_connection() as connection:
        existing = connection.execute(
            """
            SELECT *
            FROM product_prices
            WHERE product_id = ?
            """,
            (product_id,),
        ).fetchone()

        if existing is None:
            pricing_mode = "smart_auto"
            manual_price = None
            fixed_profit = None
            profit_percent = None
        else:
            pricing_mode = (
                existing["pricing_mode"]
                or "smart_auto"
            )
            manual_price = existing["manual_price_vnd"]
            fixed_profit = existing["fixed_profit_vnd"]
            profit_percent = existing["profit_percent"]

        smart_price = calculate_smart_price(
            source_price_vnd
        )

        effective_price = calculate_effective_price(
            source_price_vnd=source_price_vnd,
            pricing_mode=pricing_mode,
            manual_price_vnd=manual_price,
            fixed_profit_vnd=fixed_profit,
            profit_percent=profit_percent,
        )

        connection.execute(
            """
            INSERT INTO product_prices (
                product_id,
                product_name,
                source_price_usd,
                source_price_vnd,
                calculated_price_vnd,
                pricing_mode,
                effective_price_vnd
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id) DO UPDATE SET
                product_name = excluded.product_name,
                source_price_usd = excluded.source_price_usd,
                source_price_vnd = excluded.source_price_vnd,
                calculated_price_vnd = excluded.calculated_price_vnd,
                effective_price_vnd = excluded.effective_price_vnd,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                product_id,
                product_name,
                source_price_usd,
                source_price_vnd,
                smart_price,
                pricing_mode,
                effective_price,
            ),
        )
    return int(effective_price)


def get_product_pricing(
    product_id: str,
) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT *
            FROM product_prices
            WHERE product_id = ?
            """,
            (product_id,),
        ).fetchone()

    if row is None:
        return None

    return dict(row)


def get_product_pricing_many(product_ids: list[str] | tuple[str, ...] | set[str]) -> dict[str, dict[str, Any]]:
    ids = [str(product_id) for product_id in product_ids if str(product_id)]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM product_prices WHERE product_id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
    return {str(row["product_id"]): dict(row) for row in rows}


def set_product_pricing(
    product_id: str,
    pricing_mode: str,
    value: float | int | None = None,
) -> None:
    if pricing_mode not in VALID_MODES:
        raise ValueError(
            "Chế độ giá không hợp lệ."
        )

    product = get_product_pricing(product_id)

    if product is None:
        raise ValueError(
            "Không tìm thấy sản phẩm trong database."
        )

    manual_price = None
    fixed_profit = None
    profit_percent = None

    if pricing_mode == "manual":
        manual_price = int(value or 0)

        if manual_price <= 0:
            raise ValueError(
                "Giá bán thủ công phải lớn hơn 0."
            )

    elif pricing_mode == "fixed_profit":
        fixed_profit = int(value or 0)

        if fixed_profit < 0:
            raise ValueError(
                "Tiền lãi không được âm."
            )

    elif pricing_mode == "percent":
        profit_percent = float(value or 0)

        if profit_percent < 0:
            raise ValueError(
                "Phần trăm lợi nhuận không được âm."
            )

    source_price_vnd = int(
        product["source_price_vnd"]
    )

    effective_price = calculate_effective_price(
        source_price_vnd=source_price_vnd,
        pricing_mode=pricing_mode,
        manual_price_vnd=manual_price,
        fixed_profit_vnd=fixed_profit,
        profit_percent=profit_percent,
    )

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE product_prices
            SET
                pricing_mode = ?,
                manual_price_vnd = ?,
                fixed_profit_vnd = ?,
                profit_percent = ?,
                effective_price_vnd = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE product_id = ?
            """,
            (
                pricing_mode,
                manual_price,
                fixed_profit,
                profit_percent,
                effective_price,
                product_id,
            ),
        )


def get_effective_price(
    product_id: str,
    calculated_price_vnd: int | None = None,
) -> int:
    product = get_product_pricing(product_id)

    if product is None:
        return int(calculated_price_vnd or 0)

    return int(
        product["effective_price_vnd"]
        or calculated_price_vnd
        or 0
    )


# Giữ tương thích với backend cũ
def get_manual_price(
    product_id: str,
) -> int | None:
    product = get_product_pricing(product_id)

    if product is None:
        return None

    if product["pricing_mode"] != "manual":
        return None

    value = product["manual_price_vnd"]

    return int(value) if value is not None else None


def set_manual_price(
    product_id: str,
    manual_price_vnd: int | None,
) -> None:
    if manual_price_vnd is None:
        set_product_pricing(
            product_id,
            "smart_auto",
        )
        return

    set_product_pricing(
        product_id,
        "manual",
        manual_price_vnd,
    )


initialize_database()