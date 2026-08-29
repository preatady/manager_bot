# Catalog Advertising Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phát hiện sản phẩm mới hoặc mọi lần tăng kho, tạo đề xuất quảng cáo dùng chung cho SmartOps Dashboard và Telegram Manager Bot, rồi chỉ gửi tới khách hàng sau một lần duyệt hợp lệ.

**Architecture:** Giữ nguyên `CatalogService` và các provider; nối một observer sau refresh thành công để ghi stock state và proposal trong SQLite. Dashboard và Manager Bot dùng cùng state machine/CAS, còn delivery worker riêng xác minh lại catalog và gửi theo target bền vững để có thể tiếp tục sau restart.

**Tech Stack:** Python 3.11, FastAPI, Jinja2, python-telegram-bot 22.8, httpx, SQLite, `unittest` chuẩn của Python.

## Global Constraints

- Không gửi quảng cáo khi proposal chưa được admin duyệt.
- Mọi lần tăng kho dương đều được ghi nhận; không áp dụng ngưỡng số lượng hoặc phần trăm.
- Nhiều lần tăng cùng sản phẩm trong 5 phút cập nhật một proposal pending và đặt lại debounce.
- Proposal pending hết hạn sau 24 giờ; lần tăng mới làm mới hạn.
- Lần quan sát khỏe, không rỗng đầu tiên của từng provider chỉ tạo baseline, không biến catalog cũ thành sản phẩm mới.
- Duyệt từ Dashboard và Manager Bot phải dùng compare-and-swap để chỉ một nơi thắng.
- Xác minh lại product ID, trạng thái bán, giá và kho trước khi gửi.
- Product hết hàng hoặc bị pause trước lúc gửi phải bị hủy.
- Delivery phải bỏ qua target đã gửi thành công sau restart.
- Không suy luận sản phẩm bị xóa/hết hàng từ một response thiếu do provider lỗi.
- Không ghi bot token, API key hoặc secret vào log/audit.
- Worker auto-broadcast cũ không còn được khởi động; dữ liệu rule cũ được giữ nguyên.
- Broadcast/test thủ công hiện có vẫn hoạt động.
- Không thay đổi service mua hàng, thanh toán, provider API hoặc normalization catalog.
- Không gửi tin Telegram thật trong test hoặc trong quá trình triển khai.

---

## File Map

### Tạo mới

- `tests/__init__.py`: đánh dấu test package.
- `tests/support.py`: isolated SQLite fixture và product/user builders.
- `tests/test_advertising_repository.py`: schema, state transition, CAS và target idempotency.
- `tests/test_advertising_observer.py`: baseline, new product, restock, tăng/giảm và debounce.
- `tests/test_advertising_service.py`: quyết định approve/reject, preview và renderer ba ngôn ngữ.
- `tests/test_advertising_delivery.py`: validation, resumable delivery, retry và không gửi trùng.
- `tests/test_advertising_admin.py`: query Marketing và action routes.
- `tests/test_advertising_manager_bot.py`: menu, notification/edit và callback bền vững.
- `tests/test_advertising_integration.py`: luồng catalog -> proposal -> approve -> delivery bằng fake sender.
- `app/services/advertising_repository.py`: toàn bộ truy cập SQLite cho proposal, target và CAS.
- `app/services/advertising_service.py`: observation orchestration, decision, message renderer và audit.
- `app/services/advertising_delivery.py`: validation catalog và resumable delivery worker.

### Chỉnh sửa

- `app/database.py`: tạo ba bảng/index mới; giữ bảng cũ.
- `app/services/catalog_service.py`: gọi observer sau refresh thành công.
- `app/admin/repository.py`: đưa proposal metrics/list vào Marketing overview.
- `app/admin/routes.py`: approve/reject/retry proposal từ Dashboard.
- `templates/admin/marketing.html`: inbox, preview, trạng thái và action proposal.
- `templates/prices.html`: khóa UI tạo rule gửi thẳng cũ và dẫn tới Marketing.
- `app/services/manager_bot_service.py`: pending badge, thông báo proposal, edit và callback approve/reject.
- `price_server.py`: lifecycle delivery worker; không khởi động auto-broadcast worker cũ.

---

### Task 1: Thiết lập test harness, schema và repository state machine

**Files:**
- Create: `tests/__init__.py`
- Create: `tests/support.py`
- Create: `tests/test_advertising_repository.py`
- Create: `app/services/advertising_repository.py`
- Modify: `app/database.py:38-220`

**Interfaces:**
- Consumes: `app.database.connection()`, `app.database.initialize_database()`, `app.utils.utc_now_iso()`.
- Produces:
  - `get_proposal(proposal_id: int) -> dict[str, Any] | None`
  - `create_pending_proposal(...) -> dict[str, Any]`
  - `list_proposals(*, statuses: tuple[str, ...] | None = None, limit: int = 50) -> list[dict[str, Any]]`
  - `transition_proposal(proposal_id: int, *, expected: tuple[str, ...], target: str, values: dict[str, Any]) -> dict[str, Any] | None`
  - `ensure_targets(proposal_id: int, users: list[dict[str, Any]]) -> int`
  - `list_targets(proposal_id: int, *, statuses: tuple[str, ...], limit: int = 100) -> list[dict[str, Any]]`
  - `mark_target(proposal_id: int, telegram_id: int, *, status: str, error_text: str = "", sent_at: str | None = None) -> None`
  - `get_provider_baseline(provider: str) -> dict[str, Any] | None`
  - `mark_provider_baseline(provider: str, *, now_iso: str) -> None`

- [ ] **Step 1: Tạo isolated database fixture**

Tạo `tests/__init__.py` rỗng và `tests/support.py` với fixture không chạm database thật:

```python
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.config import settings as app_settings
from app.database import initialize_database


@contextmanager
def isolated_database():
    with TemporaryDirectory() as directory:
        test_settings = replace(
            app_settings,
            database_path=Path(directory) / "test-shop.db",
        )
        with patch("app.database.settings", test_settings):
            initialize_database()
            yield test_settings.database_path


def product(
    product_id: str = "P-1",
    *,
    name: str = "Gemini Pro",
    stock: int = 10,
    price: int = 99000,
    provider: str = "taikhoan",
) -> dict:
    return {
        "id": product_id,
        "name": name,
        "stock": stock,
        "sale_price_vnd": price,
        "provider": provider,
        "provider_label": provider,
        "ops_paused": False,
    }
```

- [ ] **Step 2: Viết failing repository tests**

Tạo `tests/test_advertising_repository.py` kiểm tra schema, partial unique/CAS và target idempotency:

```python
from unittest import TestCase

from app.database import connection
from app.services import advertising_repository as repo
from tests.support import isolated_database


class AdvertisingRepositoryTests(TestCase):
    def test_schema_creates_proposal_and_target_tables(self):
        with isolated_database():
            with connection() as conn:
                names = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            self.assertIn("bot_ad_proposals", names)
            self.assertIn("bot_ad_proposal_targets", names)
            self.assertIn("bot_ad_provider_baselines", names)

    def test_compare_and_swap_allows_only_one_approval(self):
        with isolated_database():
            proposal = repo.create_pending_proposal(
                product_id="P-1",
                product_name="Gemini Pro",
                provider="taikhoan",
                provider_label="Tài Khoản",
                event_type="restock",
                previous_stock=9,
                current_stock=10,
                total_delta=1,
                effective_vnd=99000,
                ready_at="2026-08-13T00:05:00+00:00",
                expires_at="2026-08-14T00:00:00+00:00",
                now_iso="2026-08-13T00:00:00+00:00",
            )
            first = repo.transition_proposal(
                proposal["id"],
                expected=("pending",),
                target="approved",
                values={"approved_via": "dashboard"},
            )
            second = repo.transition_proposal(
                proposal["id"],
                expected=("pending",),
                target="approved",
                values={"approved_via": "manager_bot"},
            )
            self.assertEqual("approved", first["status"])
            self.assertIsNone(second)

    def test_target_snapshot_is_idempotent(self):
        with isolated_database():
            proposal = repo.create_pending_proposal(
                product_id="P-1",
                product_name="Gemini Pro",
                provider="taikhoan",
                provider_label="Tài Khoản",
                event_type="restock",
                previous_stock=9,
                current_stock=10,
                total_delta=1,
                effective_vnd=99000,
                ready_at="2026-08-13T00:05:00+00:00",
                expires_at="2026-08-14T00:00:00+00:00",
                now_iso="2026-08-13T00:00:00+00:00",
            )
            users = [{"telegram_id": 101, "preferred_language": "vi"}]
            self.assertEqual(1, repo.ensure_targets(proposal["id"], users))
            self.assertEqual(0, repo.ensure_targets(proposal["id"], users))
```

- [ ] **Step 3: Chạy test để xác nhận RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_repository -v
```

Expected: FAIL vì module `app.services.advertising_repository` và ba bảng chưa tồn tại.

- [ ] **Step 4: Thêm schema đầy đủ vào `initialize_database()`**

Thêm SQL sau bảng auto-broadcast hiện có:

```sql
CREATE TABLE IF NOT EXISTS bot_ad_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    product_name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    provider_label TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    previous_stock INTEGER NOT NULL DEFAULT 0,
    current_stock INTEGER NOT NULL DEFAULT 0,
    total_delta INTEGER NOT NULL DEFAULT 0,
    effective_vnd INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    ready_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    manager_chat_id INTEGER,
    manager_message_id INTEGER,
    manager_notified_at TEXT,
    broadcast_id INTEGER,
    approved_at TEXT,
    approved_via TEXT,
    rejected_at TEXT,
    rejected_via TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    sending_started_at TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_ad_proposal_one_open_product
ON bot_ad_proposals(product_id)
WHERE status IN ('pending', 'approved', 'sending');

CREATE INDEX IF NOT EXISTS idx_ad_proposal_queue
ON bot_ad_proposals(status, ready_at, next_attempt_at, id);

CREATE TABLE IF NOT EXISTS bot_ad_proposal_targets (
    proposal_id INTEGER NOT NULL,
    telegram_id INTEGER NOT NULL,
    language_code TEXT NOT NULL DEFAULT 'vi',
    status TEXT NOT NULL DEFAULT 'queued',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    error_text TEXT NOT NULL DEFAULT '',
    sent_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (proposal_id, telegram_id),
    FOREIGN KEY (proposal_id) REFERENCES bot_ad_proposals(id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_ad_target_queue
ON bot_ad_proposal_targets(proposal_id, status, telegram_id);

CREATE TABLE IF NOT EXISTS bot_ad_provider_baselines (
    provider TEXT PRIMARY KEY,
    baseline_completed_at TEXT NOT NULL,
    last_success_at TEXT NOT NULL
);
```

- [ ] **Step 5: Tạo repository API tối thiểu**

Trong `app/services/advertising_repository.py`, định nghĩa constants và các hàm public ở phần Interfaces. `transition_proposal()` phải tạo `UPDATE ... WHERE id=? AND status IN (...)`, kiểm tra `rowcount == 1`, rồi đọc lại row. `ensure_targets()` dùng `INSERT OR IGNORE`; `mark_target()` tăng attempt khi status là `failed`.

Public constructor dùng trong test và observer:

```python
def create_pending_proposal(
    *,
    product_id: str,
    product_name: str,
    provider: str,
    provider_label: str,
    event_type: str,
    previous_stock: int,
    current_stock: int,
    total_delta: int,
    effective_vnd: int,
    ready_at: str,
    expires_at: str,
    now_iso: str,
) -> dict[str, Any]:
    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO bot_ad_proposals (
                product_id, product_name, provider, provider_label,
                event_type, previous_stock, current_stock, total_delta,
                effective_vnd, status, ready_at, expires_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                product_id, product_name, provider, provider_label,
                event_type, previous_stock, current_stock, total_delta,
                effective_vnd, ready_at, expires_at, now_iso, now_iso,
            ),
        )
        proposal_id = int(cursor.lastrowid)
    return get_proposal(proposal_id) or {}
```

Sửa test dùng `create_pending_proposal()` với timestamp ISO cố định.

- [ ] **Step 6: Chạy repository tests và toàn bộ test discovery**

Run:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_repository -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Expected: repository tests PASS; discovery không có failure.

- [ ] **Step 7: Commit Task 1**

```powershell
git add app/database.py app/services/advertising_repository.py tests/__init__.py tests/support.py tests/test_advertising_repository.py
git commit -m "feat(advertising): add proposal persistence"
```

---

### Task 2: Quan sát catalog và gộp mọi lần tăng kho

**Files:**
- Create: `tests/test_advertising_observer.py`
- Create: `app/services/advertising_service.py`
- Modify: `app/services/advertising_repository.py`
- Modify: `app/services/catalog_service.py:65-175`
- Modify: `app/database.py:596-690`

**Interfaces:**
- Consumes: Task 1 repository API and normalized products from `CatalogService`.
- Produces:
  - `observe_catalog(products: list[dict[str, Any]], provider_status: dict[str, dict[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]`
  - `AdvertisingService.observe(products: list[dict[str, Any]], provider_status: dict[str, dict[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]`
  - `advertising_service: AdvertisingService`

- [ ] **Step 1: Viết failing observer tests**

Tạo `tests/test_advertising_observer.py` với các case độc lập:

```python
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from app.services.advertising_repository import list_proposals, observe_catalog
from tests.support import isolated_database, product


NOW = datetime(2026, 8, 13, 10, 0, tzinfo=timezone.utc)
HEALTHY = {"taikhoan": {"ok": True, "count": 2, "error": ""}}


class AdvertisingObserverTests(TestCase):
    def test_first_catalog_is_baseline_only(self):
        with isolated_database():
            observe_catalog([product(stock=10)], HEALTHY, now=NOW)
            self.assertEqual([], list_proposals())

    def test_new_product_after_baseline_creates_pending_proposal(self):
        with isolated_database():
            observe_catalog([product("P-1")], HEALTHY, now=NOW)
            changes = observe_catalog(
                [product("P-1"), product("P-2", stock=3)],
                HEALTHY,
                now=NOW + timedelta(minutes=1),
            )
            self.assertEqual("new_product", changes[0]["event_type"])
            self.assertEqual(3, changes[0]["current_stock"])

    def test_every_positive_increase_updates_one_pending_proposal(self):
        with isolated_database():
            observe_catalog([product(stock=10)], HEALTHY, now=NOW)
            observe_catalog([product(stock=11)], HEALTHY, now=NOW + timedelta(minutes=1))
            observe_catalog([product(stock=12)], HEALTHY, now=NOW + timedelta(minutes=2))
            proposals = list_proposals(statuses=("pending",))
            self.assertEqual(1, len(proposals))
            self.assertEqual(2, proposals[0]["total_delta"])
            self.assertEqual(12, proposals[0]["current_stock"])
            self.assertEqual(
                (NOW + timedelta(minutes=7)).isoformat(),
                proposals[0]["ready_at"],
            )

    def test_drop_to_zero_cancels_pending(self):
        with isolated_database():
            observe_catalog([product(stock=5)], HEALTHY, now=NOW)
            observe_catalog([product(stock=6)], HEALTHY, now=NOW + timedelta(minutes=1))
            observe_catalog([product(stock=0)], HEALTHY, now=NOW + timedelta(minutes=2))
            self.assertEqual("cancelled", list_proposals()[0]["status"])
```

Thêm case `0 -> 1` là `restock`, giảm nhưng còn hàng cập nhật `current_stock` mà không tạo proposal mới, product rename giữ cùng `product_id`, provider lỗi/rỗng rồi hồi phục chỉ tạo baseline ở lần khỏe đầu tiên, tăng tiếp khi `approved` cập nhật đúng proposal cũ, và kho về 0 hủy cả `approved`/`sending`.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_observer -v
```

Expected: FAIL vì `observe_catalog()` chưa tồn tại.

- [ ] **Step 3: Cài observation transaction**

Trong repository, `observe_catalog()` phải dùng một connection/transaction cho cả provider baseline, stock state, stock event và proposal. Chỉ xử lý provider có `ok=True`. Nếu provider chưa baseline, response khỏe đầu tiên có ít nhất một product chỉ upsert stock state và ghi `bot_ad_provider_baselines`; không phát event/proposal. Với provider đã baseline, proposal pending hiện có chạy update:

```sql
UPDATE bot_ad_proposals
SET product_name = ?, provider = ?, provider_label = ?,
    current_stock = ?, total_delta = total_delta + ?,
    effective_vnd = ?, ready_at = ?, expires_at = ?, updated_at = ?
WHERE id = ? AND status = 'pending'
```

Quy tắc thời gian:

```python
observed_at = now or datetime.now(timezone.utc)
ready_at = (observed_at + timedelta(minutes=5)).isoformat()
expires_at = (observed_at + timedelta(hours=24)).isoformat()
```

Khi stock tăng mà proposal đã `approved` hoặc `sending`, cập nhật snapshot kho/giá và `total_delta` trên chính proposal mở; không tạo proposal cạnh tranh và không đặt lại approval. Khi stock giảm về 0 hoặc product bị pause, CAS proposal `pending`/`approved`/`sending` sang `cancelled` với `cancel_reason="out_of_stock"` hoặc `"ops_paused"`. Khi giảm nhưng vẫn dương, chỉ cập nhật tên, giá và `current_stock` của proposal mở; không giảm `total_delta`.

- [ ] **Step 4: Tạo orchestration wrapper và hook catalog**

`AdvertisingService.observe()` gọi repository và audit proposal created/updated nhưng không ném lỗi ra catalog. Trong `CatalogService.get_products()`, sau khi gán `_products`, gọi observer trên bản đã áp dụng display name:

```python
self._products = products
self._loaded_at = time.time()
self._token_map = {product["token"]: product["id"] for product in products}
displayed_products = apply_display_names(self._products)
try:
    advertising_service.observe(
        displayed_products,
        provider_status=self.provider_status,
    )
except Exception:
    logger.exception("Advertising catalog observation failed")
return displayed_products
```

Thêm `logger = logging.getLogger(__name__)`. Không log payload provider hoặc credential.

- [ ] **Step 5: Hợp nhất helper stock cũ**

Giữ public `record_catalog_stock()` để tránh phá import tương lai, nhưng làm nó delegate về observer và trả list change:

```python
def record_catalog_stock(
    products: list[dict[str, Any]],
    provider_status: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    from app.services.advertising_repository import observe_catalog
    return observe_catalog(products, provider_status)
```

Không gọi cả wrapper và service trong cùng một refresh.

- [ ] **Step 6: Chạy observer tests và regression**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_observer -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m py_compile app\database.py app\services\catalog_service.py app\services\advertising_repository.py app\services\advertising_service.py
```

Expected: PASS, không gọi network trong tests.

- [ ] **Step 7: Commit Task 2**

```powershell
git add app/database.py app/services/catalog_service.py app/services/advertising_repository.py app/services/advertising_service.py tests/test_advertising_observer.py
git commit -m "feat(advertising): detect catalog availability changes"
```

---

### Task 3: Quyết định duyệt, hết hạn và renderer nội dung khách hàng

**Files:**
- Create: `tests/test_advertising_service.py`
- Modify: `app/services/advertising_repository.py`
- Modify: `app/services/advertising_service.py`

**Interfaces:**
- Consumes: Task 1 CAS and Task 2 proposals.
- Produces:
  - `approve(proposal_id: int, *, via: str, now: datetime | None = None) -> dict[str, Any]`
  - `reject(proposal_id: int, *, via: str, now: datetime | None = None) -> dict[str, Any]`
  - `expire_pending(*, now: datetime | None = None) -> int`
  - `render_messages(product: dict[str, Any]) -> dict[str, str]`
  - `build_buy_keyboard(product: dict[str, Any], lang: str) -> InlineKeyboardMarkup`

- [ ] **Step 1: Viết failing decision/renderer tests**

```python
from datetime import datetime, timezone
from unittest import TestCase

from app.services.advertising_service import AdvertisingService, render_messages
from tests.support import isolated_database, product


class AdvertisingServiceTests(TestCase):
    def test_approve_is_single_winner(self):
        with isolated_database():
            service = AdvertisingService()
            provider_status = {"taikhoan": {"ok": True, "count": 1, "error": ""}}
            proposal = service.observe(
                [product()],
                provider_status,
                now=datetime(2026, 8, 13, tzinfo=timezone.utc),
            )
            self.assertEqual([], proposal)
            service.observe(
                [product(stock=11)],
                provider_status,
                now=datetime(2026, 8, 13, 0, 1, tzinfo=timezone.utc),
            )
            pending = service.pending(limit=1)[0]
            self.assertEqual("approved", service.approve(pending["id"], via="dashboard")["status"])
            self.assertEqual("approved", service.approve(pending["id"], via="manager_bot")["status"])

    def test_customer_copy_emphasizes_availability_not_delta(self):
        messages = render_messages(product(name="Gemini Pro", stock=12, price=99000))
        self.assertIn("Sản phẩm đang có hàng", messages["vi"])
        self.assertNotIn("12 sản phẩm vừa nhập", messages["vi"])
        self.assertIn("99.000đ", messages["vi"])
        self.assertIn("currently available", messages["en"])
        self.assertIn("现货", messages["zh"])
```

Case approve lần hai trả state hiện tại nhưng không ghi audit/queue lần hai. Thêm test pending quá hạn chuyển `expired` và reject sau approve không đổi state.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_service -v
```

Expected: FAIL vì decision API và renderer chưa tồn tại.

- [ ] **Step 3: Cài decision API**

`approve()` chỉ chấp nhận `via in {"dashboard", "manager_bot"}`. Trước CAS, gọi `expire_pending(now=...)`. Nếu CAS thua, trả row hiện tại. Khi thắng, ghi `approved_at`, `approved_via`, `next_attempt_at=now` và audit `advertising.proposal_approved`.

`reject()` tương tự với `pending -> rejected`, `rejected_at`, `rejected_via`. Không cho reject `approved`, `sending` hoặc `sent`.

- [ ] **Step 4: Cài renderer và keyboard**

Renderer trả đúng ba key `vi`, `en`, `zh`; dùng plain text. Keyboard dùng callback sản phẩm hiện có:

```python
def build_buy_keyboard(product: dict[str, Any], lang: str) -> InlineKeyboardMarkup:
    labels = {"vi": "Mua ngay", "en": "Buy now", "zh": "立即购买"}
    price = format_vnd(int(product.get("sale_price_vnd") or product.get("effective_vnd") or 0))
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            text=f"🛒 {labels.get(lang, labels['vi'])} • {price}"[:64],
            callback_data=f"pd:{product_token(str(product['id']))}",
        )
    ]])
```

Không dùng HTML parse mode trong quảng cáo tự động.

- [ ] **Step 5: Chạy service tests và regression**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_service -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 3**

```powershell
git add app/services/advertising_repository.py app/services/advertising_service.py tests/test_advertising_service.py
git commit -m "feat(advertising): add approval decisions and customer copy"
```

---

### Task 4: Delivery worker có khả năng tiếp tục sau restart

**Files:**
- Create: `tests/test_advertising_delivery.py`
- Create: `app/services/advertising_delivery.py`
- Modify: `app/services/advertising_repository.py`

**Interfaces:**
- Consumes: approved proposals, `catalog_service`, `list_all_users()`, broadcast log API, Task 3 renderer/keyboard.
- Produces:
  - `AdvertisingDeliveryService(catalog, sender)`
  - `async process_once() -> bool`
  - `recover_stale(*, now: datetime | None = None) -> int`
  - `advertising_delivery_service`

- [ ] **Step 1: Viết failing delivery tests với fake catalog/sender**

```python
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from app.services.advertising_delivery import AdvertisingDeliveryService
from app.services import advertising_repository as repo
from tests.support import isolated_database, product


class FakeCatalog:
    provider_status = {"taikhoan": {"ok": True, "error": ""}}

    def __init__(self, products):
        self.products = products

    async def get_products(self, *, force_refresh=False):
        return self.products


class AdvertisingDeliveryTests(IsolatedAsyncioTestCase):
    def create_approved(self, users):
        proposal = repo.create_pending_proposal(
            product_id="P-1",
            product_name="Gemini Pro",
            provider="taikhoan",
            provider_label="Tài Khoản",
            event_type="restock",
            previous_stock=9,
            current_stock=10,
            total_delta=1,
            effective_vnd=99000,
            ready_at="2026-08-13T00:00:00+00:00",
            expires_at="2026-08-14T00:00:00+00:00",
            now_iso="2026-08-13T00:00:00+00:00",
        )
        approved = repo.transition_proposal(
            proposal["id"],
            expected=("pending",),
            target="approved",
            values={
                "approved_via": "dashboard",
                "next_attempt_at": "2026-08-13T00:00:00+00:00",
            },
        )
        repo.ensure_targets(approved["id"], users)
        return approved["id"]

    async def test_restart_skips_targets_already_sent(self):
        with isolated_database():
            sender = AsyncMock()
            service = AdvertisingDeliveryService(FakeCatalog([product()]), sender)
            users = [
                {"telegram_id": 101, "preferred_language": "vi"},
                {"telegram_id": 102, "preferred_language": "vi"},
            ]
            proposal_id = self.create_approved(users)
            repo.mark_target(
                proposal_id,
                101,
                status="sent",
                sent_at="2026-08-13T00:00:00+00:00",
            )
            await service.process_once()
            sender.assert_awaited_once()
            self.assertEqual(102, sender.await_args.kwargs["telegram_id"])

    async def test_out_of_stock_cancels_without_sending(self):
        with isolated_database():
            sender = AsyncMock()
            service = AdvertisingDeliveryService(FakeCatalog([product(stock=0)]), sender)
            proposal_id = self.create_approved([])
            await service.process_once()
            sender.assert_not_awaited()
            self.assertEqual("cancelled", repo.get_proposal(proposal_id)["status"])
```

Thêm tests: paused, invalid price, provider lỗi giữ approved/backoff, target lỗi retry ba lần, broadcast ID được tái sử dụng, observer cancel giữa vòng gửi làm các target còn lại không được gọi, và hoàn tất dùng CAS không ghi đè `cancelled` thành `sent`.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_delivery -v
```

Expected: FAIL vì delivery service chưa tồn tại.

- [ ] **Step 3: Thêm queue/lease repository functions**

Thêm các hàm:

```python
def claim_next_ready(now_iso: str) -> dict[str, Any] | None
def recover_stale_sending(stale_before_iso: str) -> int
def attach_broadcast_id(proposal_id: int, broadcast_id: int) -> dict[str, Any]
def schedule_retry(proposal_id: int, *, error: str, next_attempt_at: str) -> dict[str, Any]
def fail_proposal(proposal_id: int, *, error: str) -> dict[str, Any]
def complete_proposal(proposal_id: int, *, sent_total: int, failed_total: int) -> dict[str, Any]
```

`claim_next_ready()` dùng transaction `BEGIN IMMEDIATE`, chọn đúng một row `approved` tới hạn, rồi CAS sang `sending`; worker không tự claim `failed`. `schedule_retry()` trả `sending -> approved` với backoff. Chỉ sau lần lỗi toàn cục thứ năm mới dùng `fail_proposal()` để dừng ở `failed`. `recover_stale_sending()` chỉ trả lease quá 10 phút về `approved`; target `sending` tương ứng trở về `queued`.

- [ ] **Step 4: Cài validation và delivery**

`process_once()` thực hiện đúng thứ tự:

1. Recover stale lease.
2. Claim một proposal.
3. Refresh catalog.
4. Nếu provider của proposal lỗi và product không có, schedule retry; không cancel.
5. Nếu product có nhưng `stock <= 0`, `ops_paused`, hoặc giá `<= 0`, cancel.
6. Tạo/reuse broadcast log.
7. Snapshot `list_all_users()` vào targets bằng insert-ignore.
8. Gửi chỉ target chưa sent, tối đa ba lần mỗi target.
9. Ghi `log_broadcast_target()` và cập nhật `sent_total` của log hiện có.
10. Trước mỗi target, đọc lại proposal; nếu observer đã chuyển sang `cancelled`, dừng ngay phần chưa gửi.
11. Mark proposal sent bằng CAS chỉ khi vẫn là `sending`; nếu một số user block bot thì lưu tổng failed nhưng không retry target terminal.

Sender production:

```python
async def telegram_customer_sender(
    *,
    telegram_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup,
) -> None:
    bot = Bot(token=settings.bot_token)
    await bot.send_message(
        chat_id=telegram_id,
        text=text,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )
```

Trong một `process_once`, tái sử dụng một `Bot` context thay vì tạo client cho từng user. Chèn delay 40ms giữa target để không burst.

- [ ] **Step 5: Chạy delivery tests và regression**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_delivery -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Expected: PASS; `AsyncMock` xác nhận không có network thật.

- [ ] **Step 6: Commit Task 4**

```powershell
git add app/services/advertising_repository.py app/services/advertising_delivery.py tests/test_advertising_delivery.py
git commit -m "feat(advertising): add resumable approved delivery"
```

---

### Task 5: SmartOps Marketing inbox và action routes

**Files:**
- Create: `tests/test_advertising_admin.py`
- Modify: `app/admin/repository.py:941-970`
- Modify: `app/admin/routes.py:837-845`
- Modify: `templates/admin/marketing.html`

**Interfaces:**
- Consumes: Task 3 `approve()`/`reject()` and proposal list API.
- Produces:
  - `POST /admin/marketing/proposals/{proposal_id}/approve`
  - `POST /admin/marketing/proposals/{proposal_id}/reject`
  - `POST /admin/marketing/proposals/{proposal_id}/retry`
  - `marketing_overview()["proposals"]` and `marketing_overview()["proposal_stats"]`.

- [ ] **Step 1: Viết failing admin tests**

Test repository overview với isolated DB và route trực tiếp bằng Starlette `Request`:

```python
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from starlette.requests import Request

from app.admin.routes import approve_ad_proposal


def request_for(path: str) -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "scheme": "http",
        "server": ("testserver", 80),
        "query_string": b"",
    })


class AdvertisingAdminTests(IsolatedAsyncioTestCase):
    async def test_dashboard_approve_uses_dashboard_source(self):
        with patch("app.admin.routes.advertising_service.approve") as approve:
            approve.return_value = {"id": 7, "status": "approved"}
            response = await approve_ad_proposal(request_for("/admin/marketing/proposals/7/approve"), 7)
            approve.assert_called_once_with(7, via="dashboard", ip_address="127.0.0.1")
            self.assertEqual(303, response.status_code)
```

Thêm test Marketing overview nhóm pending/history và template render có nút approve/reject nhưng không có nút gửi thẳng.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_admin -v
```

Expected: FAIL vì route và context proposal chưa tồn tại.

- [ ] **Step 3: Mở rộng overview và routes**

`marketing_overview()` lấy:

```python
pending = list_proposals(statuses=("pending", "approved", "sending", "failed"), limit=50)
history = list_proposals(statuses=("sent", "rejected", "cancelled", "expired"), limit=30)
proposal_stats = proposal_status_counts()
```

Routes gọi service, audit nằm trong service, rồi `_go()` về `/admin/marketing` với notice nêu trạng thái thực tế. Retry chỉ cho proposal `failed` đã hết auto retry; trong cùng transaction phải từ chối nếu `product_id` đã có proposal `pending`, `approved` hoặc `sending`. Không retry `cancelled`/`out_of_stock`; chờ lần tăng kho mới tạo proposal mới. Test riêng tình huống failed cũ + pending mới để xác nhận retry không thay đổi cả hai row.

- [ ] **Step 4: Xây Marketing inbox bằng component hiện có**

Trong template, thêm section trước rule cũ:

```html
<section class="card table-card">
  <div class="card-head">
    <div>
      <h3>Đề xuất quảng cáo chờ duyệt</h3>
      <p>{{ data.proposal_stats.pending }} đề xuất đang chờ quyết định.</p>
    </div>
  </div>
  <div class="rule-list">
    {% for p in data.proposals %}
    <article class="rule-item">
      <span class="rule-icon on">↗</span>
      <div>
        <b>{{ p.product_name }}</b>
        <p>{{ p.provider_label }} · {{ p.effective_vnd|vnd }} · Kho {{ p.current_stock }} · {{ p.updated_at|dt }}</p>
        <small>{{ p.preview_vi }}</small>
      </div>
      <div class="row-actions">
        {% if p.status == 'pending' %}
        <form method="post" action="/admin/marketing/proposals/{{ p.id }}/approve"><button class="btn primary">Duyệt gửi</button></form>
        <form method="post" action="/admin/marketing/proposals/{{ p.id }}/reject"><button class="btn">Bỏ qua</button></form>
        {% else %}
        <span class="status {{ p.status }}">{{ p.status }}</span>
        {% endif %}
      </div>
    </article>
    {% else %}
    <div class="empty compact">Chưa có đề xuất quảng cáo.</div>
    {% endfor %}
  </div>
</section>
```

Dùng class hệ thống hiện tại; chỉ thêm CSS tối thiểu nếu layout action bị vỡ.

- [ ] **Step 5: Chạy admin tests và template compile**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_admin -v
.\.venv\Scripts\python.exe -c "from jinja2 import Environment, FileSystemLoader; Environment(loader=FileSystemLoader('templates')).get_template('admin/marketing.html'); print('template ok')"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Expected: PASS và `template ok`.

- [ ] **Step 6: Commit Task 5**

```powershell
git add app/admin/repository.py app/admin/routes.py templates/admin/marketing.html tests/test_advertising_admin.py
git commit -m "feat(advertising): add SmartOps approval inbox"
```

---

### Task 6: Telegram Manager Bot approval và đồng bộ tin nhắn

**Files:**
- Create: `tests/test_advertising_manager_bot.py`
- Modify: `app/services/advertising_repository.py`
- Modify: `app/services/manager_bot_service.py:190-350,550-630`

**Interfaces:**
- Consumes: Task 3 decision API và proposal repository.
- Produces:
  - `/quangcaoduyet` command.
  - `mgr:ad:list`, `mgr:ad:approve:{id}`, `mgr:ad:reject:{id}`, `mgr:ad:refresh:{id}` callbacks.
  - `_maybe_send_advertising_proposals(client, token, admin_id, cfg) -> None`.

- [ ] **Step 1: Viết failing Manager Bot tests**

```python
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from app.services.manager_bot_service import ManagerBotService


class AdvertisingManagerBotTests(IsolatedAsyncioTestCase):
    async def test_callback_approves_persistent_proposal_id(self):
        service = ManagerBotService()
        service._api = AsyncMock(return_value=True)
        service._send = AsyncMock()
        callback = {
            "id": "cb-1",
            "data": "mgr:ad:approve:42",
            "message": {"message_id": 9, "chat": {"id": 123}},
        }
        with patch("app.services.manager_bot_service.advertising_service.approve") as approve:
            approve.return_value = {"id": 42, "status": "approved", "product_name": "Gemini Pro"}
            await service._handle_callback(AsyncMock(), "manager-token", 123, callback)
            approve.assert_called_once_with(42, via="manager_bot")

    async def test_ready_proposal_edits_existing_manager_message(self):
        service = ManagerBotService()
        service._send = AsyncMock(return_value={"message_id": 77})
        service._edit = AsyncMock()
        with patch("app.services.manager_bot_service.advertising_service.ready_for_manager") as ready:
            ready.return_value = [{"id": 42, "manager_message_id": 77, "product_name": "Gemini Pro"}]
            await service._maybe_send_advertising_proposals(AsyncMock(), "manager-token", 123, {"alerts_enabled": True})
            service._edit.assert_awaited_once()
            service._send.assert_not_awaited()
```

Thêm tests: menu pending badge, alerts off không gửi, Dashboard đã approve làm callback chỉ cập nhật trạng thái, callback từ sender khác vẫn bị chặn bởi `_handle_update()` hiện có.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_manager_bot -v
```

Expected: FAIL vì command/callback/method chưa tồn tại.

- [ ] **Step 3: Thêm command, menu và list**

Thêm command `quangcaoduyet`, handler `/quangcaoduyet`, menu badge `Quảng cáo chờ duyệt (N)` và callback `mgr:ad:list`. Danh sách tối đa 8 proposal, mỗi proposal có nút mở preview.

Callback proposal không dùng `_action_token()` vì token RAM mất sau restart. Parse proposal ID bằng kiểm tra `str.isdigit()` và giới hạn ID dương.

- [ ] **Step 4: Thêm notification/edit và callback decisions**

Mỗi vòng `_run()`, sau `_maybe_send_alerts()`, gọi:

```python
await self._maybe_send_advertising_proposals(
    client,
    token,
    admin_id,
    cfg,
)
```

Tin Manager hiển thị tên, nguồn, giá, kho, tổng delta, detected/updated time và preview khách hàng. Keyboard:

```python
[
    [
        {"text": "✅ Duyệt gửi", "callback_data": f"mgr:ad:approve:{proposal_id}"},
        {"text": "❌ Bỏ qua", "callback_data": f"mgr:ad:reject:{proposal_id}"},
    ],
    [{"text": "↻ Làm mới", "callback_data": f"mgr:ad:refresh:{proposal_id}"}],
]
```

Sau send/edit thành công, lưu `manager_chat_id`, `manager_message_id`, `manager_notified_at`. Sau decision, edit chính message callback thành trạng thái cuối và bỏ keyboard.

- [ ] **Step 5: Chạy Manager tests và regression**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_manager_bot -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Expected: PASS, không gọi Telegram thật.

- [ ] **Step 6: Commit Task 6**

```powershell
git add app/services/advertising_repository.py app/services/manager_bot_service.py tests/test_advertising_manager_bot.py
git commit -m "feat(advertising): add Manager Bot proposal approval"
```

---

### Task 7: Lifecycle worker và khóa đường auto-send cũ

**Files:**
- Create: `tests/test_advertising_integration.py`
- Modify: `price_server.py:701-785`
- Modify: `templates/prices.html:190-215,325-335`

**Interfaces:**
- Consumes: `advertising_delivery_service.process_once()`.
- Produces: `_advertising_delivery_worker()` được start/stop cùng FastAPI; `_auto_broadcast_worker()` không được start.

- [ ] **Step 1: Viết failing lifecycle/integration test**

```python
import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import price_server


class AdvertisingLifecycleTests(IsolatedAsyncioTestCase):
    async def test_delivery_worker_processes_and_waits(self):
        stop = asyncio.Event()
        with patch.object(
            price_server.advertising_delivery_service,
            "process_once",
            AsyncMock(side_effect=[True, False]),
        ) as process:
            task = asyncio.create_task(price_server._advertising_delivery_worker(stop_event=stop))
            await asyncio.sleep(0)
            stop.set()
            await task
            self.assertGreaterEqual(process.await_count, 1)

    def test_startup_no_longer_schedules_legacy_auto_broadcast(self):
        source = open("price_server.py", encoding="utf-8").read()
        startup = source[source.index("async def _start_auto_broadcast_worker"):source.index("@app.on_event(\"shutdown\")")]
        self.assertNotIn("_auto_broadcast_worker()", startup)
```

Integration case dùng isolated DB, fake catalog và fake sender để đi hết baseline -> tăng -> approve -> process -> sent, rồi process lại xác nhận sender không tăng call count.

- [ ] **Step 2: Chạy test để xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_integration -v
```

Expected: FAIL vì worker mới chưa tồn tại và startup vẫn schedule legacy auto worker.

- [ ] **Step 3: Thêm delivery worker lifecycle**

Worker hỗ trợ stop event cho test và production:

```python
async def _advertising_delivery_worker(stop_event: asyncio.Event | None = None) -> None:
    while stop_event is None or not stop_event.is_set():
        processed = await advertising_delivery_service.process_once()
        if not processed:
            await asyncio.sleep(5)
```

Thêm `_advertising_delivery_task`; startup tạo task này. Shutdown cancel/await task giống các worker hiện có.

- [ ] **Step 4: Ngừng start auto-broadcast cũ và cập nhật Pricing UI**

- Không xóa hàm/bảng rule cũ trong cùng task để giữ lịch sử và tránh migration phá dữ liệu.
- Xóa duy nhất dòng startup tạo `_auto_broadcast_worker()`.
- Trong `templates/prices.html`, thay panel “Tự động gửi theo điều kiện” bằng thông báo:

```html
<a class="schedule promo-automation-toggle" href="/admin/marketing">
  <span>
    <b>Đề xuất quảng cáo có duyệt</b>
    <small>Mọi lần tăng kho được đưa vào Marketing và Telegram Manager.</small>
  </span>
  <i>→</i>
</a>
```

- Gỡ JavaScript save/disable/load auto rule khỏi drawer.
- Giữ nguyên form broadcast, nút `Gửi test` và `Gửi tất cả` thủ công.

- [ ] **Step 5: Chạy lifecycle, integration và template tests**

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_advertising_integration -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m py_compile price_server.py
.\.venv\Scripts\python.exe -c "from jinja2 import Environment, FileSystemLoader; env=Environment(loader=FileSystemLoader('templates')); env.get_template('prices.html'); env.get_template('admin/marketing.html'); print('templates ok')"
```

Expected: PASS và `templates ok`.

- [ ] **Step 6: Commit Task 7**

```powershell
git add price_server.py templates/prices.html tests/test_advertising_integration.py
git commit -m "feat(advertising): enforce approved delivery lifecycle"
```

---

### Task 8: Full regression, visual QA và vận hành an toàn

**Files:**
- Modify only if verification exposes a scoped defect.
- Review: all files from Tasks 1-7.

**Interfaces:**
- Consumes: complete feature.
- Produces: verification evidence and final handoff; no real customer broadcast.

- [ ] **Step 1: Kiểm tra schema migration trên bản sao database**

Tạo temporary copy bằng PowerShell `Copy-Item` từ `data/shop.db` sang một thư mục temp riêng, patch `app.database.settings` trong một one-off Python process, chạy `initialize_database()`, rồi kiểm tra:

```sql
SELECT name FROM sqlite_master
WHERE name IN (
    'bot_ad_proposals',
    'bot_ad_proposal_targets',
    'bot_ad_provider_baselines'
);
```

Expected: đủ ba bảng; số row các bảng cũ trước/sau không đổi. Không chạy mutation test trên database production.

- [ ] **Step 2: Chạy full automated verification**

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m py_compile bot.py price_server.py app\database.py app\admin\repository.py app\admin\routes.py app\services\catalog_service.py app\services\advertising_repository.py app\services\advertising_service.py app\services\advertising_delivery.py app\services\manager_bot_service.py
git diff --check
```

Expected: tất cả tests PASS, compile exit 0, `git diff --check` không báo lỗi ở file thuộc feature.

- [ ] **Step 3: Kiểm tra không có đường auto-send không duyệt**

```powershell
rg -n "_auto_broadcast_worker|_process_auto_broadcast_rules_once|_broadcast_text_to_users" price_server.py
rg -n "broadcast/rule/save|saveAutoRuleBtn|autoEnabled" templates\prices.html
```

Expected:

- Legacy functions có thể còn để tương thích nhưng không được startup gọi.
- Pricing UI không còn nút/lệnh tạo auto-send mới.
- Delivery quảng cáo mới chỉ bắt đầu từ proposal status `approved`.

- [ ] **Step 4: Visual QA Dashboard bằng dữ liệu test cô lập**

Chạy app với database test có một proposal pending và customer sender fake/disabled. Kiểm tra ở viewport desktop và 620px:

- Card proposal không tràn ngang.
- Preview, giá, kho và nguồn đọc được.
- Nút approve/reject rõ ràng.
- Sau approve, trạng thái đổi sang approved/sending mà không submit hai lần.
- Marketing history vẫn hiển thị broadcast cũ.

Không click nút gây gửi thật nếu app đang trỏ production database/token.

- [ ] **Step 5: Review phạm vi và dữ liệu nhạy cảm**

```powershell
git status --short
$implementationBase = git rev-list -n 1 --grep="docs: plan catalog advertising approval workflow" HEAD
git diff --stat "$implementationBase..HEAD"
git diff "$implementationBase..HEAD" -- . ':!docs/superpowers'
rg -n "bot[0-9]+:|TELEGRAM_BOT_TOKEN=|API_KEY=" app tests price_server.py templates
```

Expected: tìm được đúng commit kế hoạch trong `$implementationBase`, chỉ file trong File Map thay đổi và không có token/API key thật trong diff.

- [ ] **Step 6: Commit verification-only fixes nếu có**

Nếu Step 1-5 phát hiện defect thuộc phạm vi, viết failing regression test trước, sửa tối thiểu, chạy lại toàn bộ Step 2, rồi commit exact files:

```powershell
$changedFiles = git diff --name-only
$changedFiles
# Chỉ sau khi đối chiếu danh sách trên với defect vừa sửa:
git add -- tests/test_advertising_delivery.py app/services/advertising_delivery.py
git commit -m "fix(advertising): address final verification finding"
```

Hai path trong ví dụ là cặp file cho defect delivery. Nếu defect thuộc component khác, thay bằng đúng file test regression và file production hiển thị trong `$changedFiles`; tuyệt đối không dùng `git add .`.

Nếu không có defect, không tạo commit rỗng.

- [ ] **Step 7: Handoff không gửi thật**

Báo cáo:

- Số tests và kết quả.
- Ba bảng mới và migration đã xác minh trên bản sao.
- Dashboard/Manager Bot dùng chung proposal ID/CAS.
- Legacy auto worker không còn được start.
- Không có tin khách hàng thật được gửi trong verification.
- Các thay đổi ngoài phạm vi của user được giữ nguyên.

---

## Plan Self-Review

### Spec coverage

- Baseline/new product/mọi lần tăng kho: Tasks 2 và 7.
- Debounce 5 phút/expiry 24 giờ: Tasks 2-3.
- Dashboard và Manager Bot shared approval: Tasks 3, 5, 6.
- Fresh validation trước send: Task 4.
- Resume/no duplicate targets: Tasks 1 và 4.
- Provider partial failure safety: Tasks 2 và 4.
- Audit/log/three languages/buy button: Tasks 3-6.
- Legacy auto-send conflict: Task 7.
- Migration/no production send/visual QA: Task 8.

### Dependency and type consistency

- Tasks 2-8 chỉ dùng repository interfaces được tạo ở Task 1 hoặc mở rộng có khai báo ở Task 4.
- `proposal_id` luôn là `int`; `product_id` luôn là normalized `str`.
- Timestamps lưu ISO 8601 UTC; display chuyển sang timezone Việt Nam bằng filter hiện có.
- Proposal decisions dùng `via` chính xác `dashboard` hoặc `manager_bot`.
- Delivery target identity luôn là `(proposal_id, telegram_id)`.

### Scope check

Đây là một workflow liên kết chặt giữa detection, approval và delivery; tách thành nhiều plan sẽ tạo trạng thái trung gian có thể gửi sai hoặc không có nơi duyệt. Tám task là các checkpoint độc lập nhưng cùng một plan, mỗi task có test/commit riêng.
