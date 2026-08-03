from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from fastapi import Request

from app.config import PROJECT_DIR
from app.database import connection
from app.utils import utc_now_iso

SESSION_COOKIE = "smartops_session"
SESSION_MAX_AGE = 8 * 60 * 60
PBKDF2_ITERATIONS = 310_000

_attempts: dict[str, deque[float]] = defaultdict(deque)


def initialize_admin_security() -> None:
    with connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admin_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL DEFAULT 'admin',
                action TEXT NOT NULL,
                entity_type TEXT NOT NULL DEFAULT '',
                entity_id TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL,
                metadata_json TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_admin_audit_created
                ON admin_audit_logs(id DESC);
            """
        )


def _get_setting(key: str, default: str = "") -> str:
    with connection() as conn:
        row = conn.execute(
            "SELECT setting_value FROM admin_settings WHERE setting_key = ?",
            (key,),
        ).fetchone()
    return str(row["setting_value"]) if row else default


def _set_setting(key: str, value: str) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_settings(setting_key, setting_value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = excluded.updated_at
            """,
            (key, value, utc_now_iso()),
        )


def admin_is_configured() -> bool:
    return bool(_get_setting("admin_password_hash"))


def _password_hash(password: str) -> str:
    password = str(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return "pbkdf2_sha256${}${}${}".format(
        PBKDF2_ITERATIONS,
        base64.urlsafe_b64encode(salt).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
    )


def _decode_b64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def verify_password(password: str) -> bool:
    encoded = _get_setting("admin_password_hash")
    if not encoded:
        return False
    try:
        algorithm, iterations, salt_raw, digest_raw = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            str(password).encode("utf-8"),
            _decode_b64(salt_raw),
            int(iterations),
        )
        return hmac.compare_digest(candidate, _decode_b64(digest_raw))
    except (TypeError, ValueError):
        return False


def set_admin_password(password: str) -> None:
    password = str(password or "")
    if len(password) < 8:
        raise ValueError("Mật khẩu quản trị phải có ít nhất 8 ký tự.")
    _set_setting("admin_password_hash", _password_hash(password))
    try:
        version = int(_get_setting("admin_session_version", "0") or 0) + 1
    except ValueError:
        version = 1
    _set_setting("admin_session_version", str(version))


def _session_secret() -> bytes:
    env_secret = os.getenv("ADMIN_SESSION_SECRET", "").strip()
    if env_secret:
        return hashlib.sha256(env_secret.encode("utf-8")).digest()

    key_path = Path(PROJECT_DIR) / "data" / ".smartops_session_key"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if key_path.exists():
        value = key_path.read_bytes().strip()
        if len(value) >= 32:
            return value
    value = secrets.token_bytes(48)
    key_path.write_bytes(value)
    return value


def _b64_json(value: dict[str, Any]) -> str:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def create_session_token() -> tuple[str, str]:
    csrf = secrets.token_urlsafe(24)
    payload = {
        "sub": "admin",
        "iat": int(time.time()),
        "exp": int(time.time()) + SESSION_MAX_AGE,
        "csrf": csrf,
        "ver": _get_setting("admin_session_version", "1"),
        "nonce": secrets.token_hex(8),
    }
    body = _b64_json(payload)
    signature = hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).digest()
    token = body + "." + base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")
    return token, csrf


def read_session_token(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    try:
        body, signature_raw = token.rsplit(".", 1)
        expected = hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _decode_b64(signature_raw)):
            return None
        payload = json.loads(_decode_b64(body).decode("utf-8"))
        if payload.get("sub") != "admin" or int(payload.get("exp") or 0) < int(time.time()):
            return None
        if str(payload.get("ver") or "") != _get_setting("admin_session_version", "1"):
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def session_from_request(request: Request) -> dict[str, Any] | None:
    return read_session_token(request.cookies.get(SESSION_COOKIE))


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded[:80]
    return request.client.host[:80] if request.client else ""


def login_allowed(request: Request) -> tuple[bool, int]:
    key = client_ip(request) or "unknown"
    now = time.time()
    bucket = _attempts[key]
    while bucket and bucket[0] < now - 300:
        bucket.popleft()
    if len(bucket) >= 8:
        return False, max(1, int(300 - (now - bucket[0])))
    return True, 0


def record_login_failure(request: Request) -> None:
    _attempts[client_ip(request) or "unknown"].append(time.time())


def clear_login_failures(request: Request) -> None:
    _attempts.pop(client_ip(request) or "unknown", None)


def same_origin_request(request: Request) -> bool:
    """Origin check for state-changing requests.

    Combined with HttpOnly + SameSite=Lax session cookies, this blocks normal
    cross-site form submissions without parsing/consuming multipart bodies.
    """
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return True
    origin = request.headers.get("origin", "").strip()
    referer = request.headers.get("referer", "").strip()
    expected = str(request.base_url).rstrip("/")
    if origin:
        return origin.rstrip("/") == expected
    if referer:
        return referer.startswith(expected + "/") or referer == expected
    # CLI/internal calls to admin endpoints are denied unless they carry the
    # AJAX CSRF header generated by SmartOps.
    return request.headers.get("x-smartops-request") == "1"
