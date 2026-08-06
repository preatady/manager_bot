from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_DIR / ".env", encoding="utf-8-sig")


def _first_env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip():
            return value.strip()
    return default


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (AttributeError, TypeError, ValueError):
        return default


def _to_float(value: str, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (AttributeError, TypeError, ValueError):
        return default


def _to_bool(value: str, default: bool = False) -> bool:
    raw = str(value or "").strip().lower()
    if raw == "":
        return default
    return raw in {"1", "true", "yes", "on", "enabled", "enable"}


def _csv_tuple(value: str) -> tuple[str, ...]:
    return tuple(
        item.strip()
        for item in str(value or "").replace("\n", ",").split(",")
        if item.strip()
    )


@dataclass(frozen=True)
class Settings:
    bot_token: str
    taikhoan_api_key: str
    admin_telegram_id: int
    database_path: Path
    bank_id: str
    bank_account: str
    bank_account_name: str
    support_username: str
    group_url: str
    group_noti: str
    hot_product_limit: int
    catalog_cache_seconds: int
    default_profit_vnd: int
    taikhoan_base_url: str
    sepay_api_key: str
    # SePay Transaction API token dùng cho đối soát dự phòng; khác webhook API key.
    sepay_api_token: str
    sepay_reconcile_hours: int
    sepay_reconcile_interval_seconds: int
    topup_prefix: str
    server_port: int

    # DataMmo chạy song song với taikhoan.app.
    datammo_api_token: str
    datammo_base_url: str
    datammo_enabled: bool
    datammo_purchase_enabled: bool
    datammo_include_service: bool
    datammo_product_ids: tuple[str, ...]
    datammo_max_products: int
    datammo_price_multiplier: float
    datammo_poll_seconds: int

    # CanBoSo Buyer API chạy như nguồn hàng thứ ba.
    canboso_api_key: str
    canboso_base_url: str
    canboso_enabled: bool
    canboso_purchase_enabled: bool
    canboso_allow_usd_wallet: bool
    canboso_include_slot_products: bool

    @property
    def support_link(self) -> str:
        username = self.support_username.lstrip("@")
        return f"https://t.me/{username}" if username else ""

    @property
    def is_bank_configured(self) -> bool:
        return bool(self.bank_id and self.bank_account)

    @property
    def datammo_configured(self) -> bool:
        return bool(self.datammo_enabled and self.datammo_api_token)

    @property
    def canboso_configured(self) -> bool:
        return bool(self.canboso_enabled and self.canboso_api_key)

    @classmethod
    def load(cls) -> "Settings":
        bot_token = _first_env("TELEGRAM_BOT_TOKEN", "BOT_TOKEN")
        if not bot_token:
            raise RuntimeError("Không tìm thấy TELEGRAM_BOT_TOKEN trong file .env")

        db_value = _first_env(
            "DATABASE_PATH",
            default=str(PROJECT_DIR / "data" / "shop.db"),
        )
        db_path = Path(db_value)
        if not db_path.is_absolute():
            db_path = PROJECT_DIR / db_path

        prefix = _first_env("TOPUP_PREFIX", default="NAPT").upper()
        prefix = "".join(ch for ch in prefix if ch.isalnum()) or "NAPT"

        return cls(
            bot_token=bot_token,
            taikhoan_api_key=_first_env("TAIKHOAN_API_KEY"),
            admin_telegram_id=_to_int(
                _first_env("ADMIN_TELEGRAM_ID", default="0"), 0
            ),
            database_path=db_path,
            bank_id=_first_env("BANK_ID", "BANK_BIN"),
            bank_account=_first_env("BANK_ACCOUNT", "BANK_ACCOUNT_NUMBER"),
            bank_account_name=_first_env("BANK_ACCOUNT_NAME"),
            support_username=_first_env("SUPPORT_USERNAME"),
            group_url=_first_env("GROUP_URL"),
            group_noti=_first_env("GROUP_NOTI"),
            hot_product_limit=max(
                1,
                _to_int(_first_env("HOT_PRODUCT_LIMIT", default="8"), 8),
            ),
            catalog_cache_seconds=max(
                30,
                _to_int(_first_env("CATALOG_CACHE_SECONDS", default="120"), 120),
            ),
            default_profit_vnd=max(
                0,
                _to_int(_first_env("DEFAULT_PROFIT_VND", default="20000"), 20000),
            ),
            taikhoan_base_url=_first_env(
                "TAIKHOAN_BASE_URL", default="https://taikhoan.app/api/partner"
            ).rstrip("/"),
            sepay_api_key=_first_env("SEPAY_API_KEY"),
            sepay_api_token=_first_env("SEPAY_API_TOKEN"),
            sepay_reconcile_hours=max(
                1,
                min(24 * 30, _to_int(_first_env("SEPAY_RECONCILE_HOURS", default="72"), 72)),
            ),
            sepay_reconcile_interval_seconds=max(
                60,
                min(24 * 60 * 60, _to_int(_first_env("SEPAY_RECONCILE_INTERVAL_SECONDS", default="600"), 600)),
            ),
            topup_prefix=prefix,
            server_port=max(
                1,
                min(65535, _to_int(_first_env("SERVER_PORT", default="8001"), 8001)),
            ),
            datammo_api_token=_first_env("DATAMMO_API_TOKEN"),
            datammo_base_url=_first_env(
                "DATAMMO_BASE_URL", default="https://datammo.com/api/v1"
            ).rstrip("/"),
            datammo_enabled=_to_bool(
                _first_env("DATAMMO_ENABLED", default="true"), True
            ),
            datammo_purchase_enabled=_to_bool(
                _first_env("DATAMMO_PURCHASE_ENABLED", default="false"), False
            ),
            datammo_include_service=_to_bool(
                _first_env("DATAMMO_INCLUDE_SERVICE", default="false"), False
            ),
            datammo_product_ids=_csv_tuple(_first_env("DATAMMO_PRODUCT_IDS")),
            datammo_max_products=max(
                1,
                min(
                    500,
                    _to_int(_first_env("DATAMMO_MAX_PRODUCTS", default="25"), 100),
                ),
            ),
            datammo_price_multiplier=max(
                0.000001,
                _to_float(_first_env("DATAMMO_PRICE_MULTIPLIER", default="1"), 1.0),
            ),
            datammo_poll_seconds=max(
                10,
                min(
                    300,
                    _to_int(_first_env("DATAMMO_POLL_SECONDS", default="20"), 20),
                ),
            ),
            canboso_api_key=_first_env("CANBOSO_API_KEY"),
            canboso_base_url=_first_env(
                "CANBOSO_BASE_URL", default="https://canboso.com"
            ).rstrip("/"),
            canboso_enabled=_to_bool(
                _first_env("CANBOSO_ENABLED", default="true"), True
            ),
            canboso_purchase_enabled=_to_bool(
                _first_env("CANBOSO_PURCHASE_ENABLED", default="false"), False
            ),
            canboso_allow_usd_wallet=_to_bool(
                _first_env("CANBOSO_ALLOW_USD_WALLET", default="false"), False
            ),
            canboso_include_slot_products=_to_bool(
                _first_env("CANBOSO_INCLUDE_SLOT_PRODUCTS", default="false"), False
            ),
        )


settings = Settings.load()
